#!/usr/bin/env python3
"""Authored v0 conditional bit-variable scene oracle; never runs a guest here.

When the native writer is run by its authorized controller, it records the
CPU-parsed graph, independently bound bitvars snapshot, and actual event
witnesses. Static branch feasibility is not credited as an executed path.
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile
HERE=Path(__file__).resolve().parent
if (HERE/'test_native.py').is_file():sys.path.insert(0,str(HERE))
else:
 ROOT=HERE.parents[2];sys.path[:0]=[str(ROOT/'source/native/qemu-scumm'),str(HERE)]
from events3_composition import load_full_view
from scene_composition import read_candidates
from test_native import QMP,expect,sha256_file
from test_v0_bitvars_native import capture,move

SETTER=0x1d
BRANCH=0x48
JUMP=0x18

def build_branch(base,value):
    if type(value) is not int or value not in (0,1):
        raise ValueError('branch input must be an authored integer 0 or 1')
    seed=[0]*512;seed[1]=2;seed[255]=128;seed[511]=99
    # v0 canonical decoder: PC3 equality compares VAR40 against zero;
    # conditional false branches to PC15. The fallthrough clears bit 7 at PC8
    # then jumps over the taken-path setter. Both branches converge at STOP19.
    code=(move(40,value)+bytes((BRANCH,40,0,7,0))+
          bytes((SETTER,1,7,0,JUMP,4,0,SETTER,1,7,1,0)))
    assert len(code)==20
    catalog={'schema':'fdisbull-scumm-full-catalog-1','version':0,'dialect':'classic',
      'code_sha256':sha256(code).hexdigest(),'code_size':len(code),'variable_count':128,
      'cutscene_exit_key':50,'game_hooks':'none','resources':[],
      'bitvars_context':{'profile':'classic_int32_shift_1','initial':seed}}
    path=base/'catalog.json';path.write_text(json.dumps(catalog,sort_keys=True)+'\n')
    return path,code,seed

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--qemu',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();binary=sha256_file(args.qemu);cases=[]
    for branch_value in (0,1):
      for mask in range(4):
       with tempfile.TemporaryDirectory(prefix='v0-bitvars-branch-') as td:
        catalog_path,code,seed=build_branch(Path(td),branch_value);raw=catalog_path.read_bytes()
        with QMP(args.qemu,0,code,40,full_catalog=catalog_path) as q:
         q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
         initial,bank,initial_snapshot,initial_packet,_=capture(q,catalog_path,code)
         expect((initial_packet['values'],initial_packet['bitvars_epoch'],initial_packet['bitvars_generation']),(seed,2,1),'branch initial bitvars checkpoint after machine reset')
         graph=read_candidates(q,bank)
         nodes={n['source']['pc']:n['instruction'] for n in graph['nodes']}
         # Static read_candidates instructions use `next` and `successors`;
         # branch/conditional fields are present on retired journal `decoded`
         # records only (asserted below), not on these graph instructions.
         expected_decode={0:(0x1a,95,3,3,'move'),3:(BRANCH,89,5,8,'equal'),
                         8:(SETTER,136,4,12,'decoded_unimplemented'),
                         12:(JUMP,93,3,15,'jump'),
                         15:(SETTER,136,4,19,'decoded_unimplemented'),
                         19:(0x00,105,1,20,'stop')}
         for pc,(opcode,handler,size,next_pc,op_name) in expected_decode.items():
          insn=nodes[pc]
          expect((insn['opcode'],insn['handler_id'],insn['size'],insn['next'],insn['op']),
                 (opcode,handler,size,next_pc,op_name),f'CPU-decoded branch instruction at {pc}')
          expect('branch' in insn or 'conditional' in insn,False,
                 f'static graph omits retirement-only branch fields at {pc}')
         branch_node=nodes[3]
         expect({(edge['kind'],edge['pc']) for edge in branch_node['successors']},{('true',8),('false',15)},'unknown branch alternatives')
         candidates={row['anchor']['pc']:row for row in graph['scene_candidates']}
         expect(candidates[8]['effect_domains'],['bitvars'],'fallthrough bit setter scene candidate')
         expect(candidates[15]['effect_domains'],['bitvars'],'taken bit setter scene candidate')
         expect(graph['qualification']['execution_observed'],False,'static branch graph is not an execution claim')
         q.run();state,bank,bits,packet,journal=capture(q,catalog_path,code)
         expected_path=[0,3,8,12,19] if branch_value==0 else [0,3,15,19]
         expect((state['status'],state['fault'],state['pc'],state['retired'],state['vars'][40]),
                (3,0,len(code),len(expected_path),branch_value),'branch execution boundary')
         expected_byte=2 if branch_value==0 else 130
         expect((bits['values'][1],packet['bitvars_generation'],packet['bitvars_epoch']),
                (expected_byte,1+branch_value,2),'branch selected bitvar state')
         expect((state['bitvars_sha256'],state['bitvars_generation'],state['bitvars_epoch']),
                (packet['bitvars_sha256'],packet['bitvars_generation'],packet['bitvars_epoch']),'branch snapshot echo')
         rows=journal['witnesses'];obs=journal['observation']
         expect((obs['dropped'],obs['exhausted']),([0,0],False),'branch journal no loss')
         if mask&1:
          zero=[row for row in rows if row['channel']==0]
          expect([row['pc'] for row in zero],expected_path,'branch retirement path')
          for row in zero:
           expect(row['source']['code_sha256'],sha256(code).hexdigest(),'branch witness source hash')
           expect((row['source']['kind'],row['source']['id'],row['slot'],row['slot_generation']),(3,1,0,0),'branch root identity')
          branch_row=next(row for row in zero if row['pc']==3)
          expect((branch_row['decoded']['branch'],branch_row['decoded']['conditional'],branch_row['branch_taken'],branch_row['next_pc'],branch_row['resolved_signed']),
                 (15,1,branch_value==1,15 if branch_value==1 else 8,[branch_value,0]),'actual conditional witness')
         changes=[row['change'] for row in rows if row['channel']==1 and row['change']['domain']=='bitvars']
         expected_change_count=int(bool(mask&2 and branch_value==1))
         expect(len(changes),expected_change_count,'branch SCENE delta count')
         if expected_change_count:
          change=changes[0];expect((change['field_name'],change['subject'],change['before'],change['after'],change['value_kind'],change['source_sha256']),
             ('byte',1,2,130,0,sha256(raw).hexdigest()),'branch SCENE byte delta')
         cases.append({'case':'conditional_set_clear','branch_value':branch_value,'version':0,'dialect':'classic','mask':mask,
           'code_hex':code.hex(),'code_sha256':sha256(code).hexdigest(),'catalog_sha256':sha256(raw).hexdigest(),
           'outcome':'executed','status':state['status'],'fault':state['fault'],'pc':state['pc'],'retired':state['retired'],
           'initial_state':deepcopy(initial),'initial_bitvars':deepcopy(initial_packet),'state':deepcopy(state),
           'bitvars':deepcopy(packet),'graph':deepcopy(graph),'observation':deepcopy(obs),'witnesses':deepcopy(rows),
           'qualification':'CPU-parsed structural candidates plus actual native state/witnesses; branch feasibility is not inferred'})
    expect(sha256_file(args.qemu),binary,'binary unchanged')
    with args.output.open('x') as out:
      json.dump({'schema':'fdisbull-v0-bitvars-branch-native-1','binary_sha256':binary,'cases':cases,
        'qualification':'authored source-bound v0 branch scope; actual witness rows and state are required when executed'},out,indent=2);out.write('\n')

if __name__=='__main__':main()
