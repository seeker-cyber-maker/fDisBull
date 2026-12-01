#!/usr/bin/env python3
"""Authored v0 bit-variable native oracle; no guest execution by this writer.

Status/reason and event-consumer integration are provisional until Studio's
shared dispatcher and QOM seam are source-reviewed. The authored tail byte is
an initial model seed, not evidence of historical game state.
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
from events3_composition import load_full_view,compose_events3,SceneInputError
from v0_bitvars_composition import compose_v0_bits
from scene_composition import read_candidates
from test_native import QMP,expect,sha256_file

SETTERS=(0x1d,0x3d,0x5d,0x7d,0x9d,0xbd,0xdd,0xfd)
GETTERS=(0x31,0x71,0xb1,0xf1)
def move(i,v):return bytes((0x1a,i,v&255))
def add(i,v):return bytes((0x5a,i,v&255))
def sub(i,v):return bytes((0x3a,i,v&255))

def build(base,case,op=0x1d,getop=0x31):
 seed=[0]*512;seed[1]=2;seed[255]=128;seed[511]=99
 flag,bit,mod=1,7,1;prefix=b''
 if case=='clear':seed[1]=130;mod=0
 if case=='same':seed[1]=130
 if case=='mask0':bit=0
 if case=='mask8':bit=8
 if case=='mask30':bit=30
 if case=='mask31':bit=31
 if case=='mod256':mod=0
 if case=='negative_flag':flag=255
 if case in ('wide','mod256','negative_flag'):
  op=0xfd;getop=0xf1
  if case=='wide':prefix=move(40,255)+add(40,2)+move(41,255)+add(41,8)+move(42,255)+add(42,2)
  elif case=='mod256':prefix=move(40,1)+move(41,7)+move(42,255)+add(42,1)
  else:prefix=move(40,0)+sub(40,1)+move(41,7)+move(42,1)
 else:prefix=move(40,flag)+move(41,bit)+move(42,mod)
 if case in ('badvar','missing_badvar'):op=0x9d
 getter_only=case in ('getter_only','missing_getter','missing_bad_destination')
 pc=len(prefix);setargs=bytes((255 if case in ('badvar','missing_badvar') else 40 if op&0x80 else flag,41 if op&0x40 else bit,42 if op&0x20 else mod))
 if getter_only:pc=0
 code=b'' if getter_only else prefix+bytes((op,))+setargs
 getter_pc=len(code);destination=255 if case in ('bad_destination','missing_bad_destination') else 50
 code+=bytes((getop,destination,40 if getop&0x80 else flag,41 if getop&0x40 else bit,0))
 cat={'schema':'fdisbull-scumm-full-catalog-1','version':0,'dialect':'classic','code_sha256':sha256(code).hexdigest(),'code_size':len(code),'variable_count':128,'cutscene_exit_key':50,'game_hooks':'none','resources':[]}
 if case not in ('missing','missing_badvar','missing_getter','missing_bad_destination'):cat['bitvars_context']={'profile':'classic_int32_shift_1','initial':seed}
 path=base/'catalog.json';path.write_text(json.dumps(cat,sort_keys=True)+'\n');return path,code,pc,getter_pc,seed,flag,bit,mod

def capture(q,path,code):
 raw=path.read_bytes();state=q.state();bank=load_full_view(code,raw,state);catalog=json.loads(raw);packet=None;bits=None
 if 'bitvars_context' in catalog:
  packet=json.loads(q.get('scumm-full-v0-bitvars-json'));bits=compose_v0_bits(catalog_bytes=raw,state=state,bits=packet,bank=bank)
 journal=compose_events3(bank=bank,journal=json.loads(q.get('scumm-events3-json')),scene=state,**({'catalog_bytes':raw,'bitvars':packet} if packet is not None else {}))
 return state,bank,bits,packet,journal

def main():
 p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();binary=sha256_file(a.qemu);cases=[]
 matrix=[('alias',op,GETTERS[i%4]) for i,op in enumerate(SETTERS)]+[(case,0x1d,0x31) for case in ('clear','same','mask0','mask8','mask30','mask31','wide','mod256','negative_flag','badvar','bad_destination','missing','missing_badvar','getter_only','missing_getter','missing_bad_destination')]
 for case,op,getop in matrix:
  baseline=None
  for mask in range(4):
   with tempfile.TemporaryDirectory(prefix='v0-bitvars-') as td:
    path,code,pc,gpc,seed,flag,bit,mod=build(Path(td),case,op,getop);raw=path.read_bytes()
    with QMP(a.qemu,0,code,40,full_catalog=path) as q:
     q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096);before,bank,b0,p0,_=capture(q,path,code);graph=read_candidates(q,bank)
     setter=None if case in ('getter_only','missing_getter','missing_bad_destination') else next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==pc)
     if setter is not None:
      expect((setter['opcode'],setter['handler_id']),(code[pc],136),'v0 setter alias and handler')
      if case=='alias':expect(code[pc],op,'authored setter alias byte')
     getter=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==gpc)
     expect((getter['opcode'],getter['handler_id']),(code[gpc],114),'v0 getter alias and handler')
     if case=='alias':expect(code[gpc],getop,'authored getter alias byte')
     candidates={n['anchor']['pc']:n for n in graph['scene_candidates']}
     if setter is not None:
      expect(candidates[pc]['effect_domains'],['bitvars'],'setter graph classification')
     expect(candidates[gpc]['effect_domains'],['bitvars','variable'],'getter graph classification')
     if p0 is not None:
      expect((p0['values'],p0['bitvars_epoch'],p0['bitvars_generation']),(seed,2,1),'initial bitvars checkpoint after machine reset')
      expect((before['bitvars_epoch'],before['bitvars_generation'],before['bitvars_sha256']),(p0['bitvars_epoch'],p0['bitvars_generation'],p0['bitvars_sha256']),'initial snapshot echo')
     q.run();state,bank,bits,packet,journal=capture(q,path,code);prefix=pc//3;getter_only=case in ('getter_only','missing_getter','missing_bad_destination');fault=case in ('badvar','bad_destination','missing_badvar','missing_bad_destination');dep=case in ('mask31','missing','missing_getter');status=5 if fault else 6 if dep else 3
     if case in ('badvar','missing_badvar','mask31','missing','missing_getter','missing_bad_destination'):retired=prefix
     elif case=='bad_destination':retired=prefix+1
     elif case=='getter_only':retired=prefix+2
     else:retired=prefix+3
     expected_pc=pc if case in ('badvar','missing_badvar','mask31','missing','missing_getter','missing_bad_destination') else gpc if case=='bad_destination' else len(code)
     expect((state['status'],state['fault'],state['pc'],state['retired']),(status,5 if fault else 0,expected_pc,retired),'bit operation boundary')
     if dep:expect(state['blocked_reason'],'v0_bitvars_shift_profile_required' if case=='mask31' else 'v0_bitvars_context_required','precise dependency')
     expected=seed.copy();setter_ran=not getter_only and case not in ('badvar','missing_badvar','mask31','missing','missing_getter','missing_bad_destination')
     if setter_ran and bit<8:expected[flag]=(seed[flag]|(1<<bit)) if mod else (seed[flag]&~(1<<bit))
     changed=setter_ran and expected[flag]!=seed[flag]
     if bits is not None:
      expect(bits['values'],expected,'entire 512-byte current vector')
      expect((packet['bitvars_epoch'],packet['bitvars_generation']),(p0['bitvars_epoch'],p0['bitvars_generation']+int(changed)),'operation epoch/generation')
      expect((state['bitvars_epoch'],state['bitvars_generation'],state['bitvars_sha256']),(packet['bitvars_epoch'],packet['bitvars_generation'],packet['bitvars_sha256']),'operation snapshot echo')
     if not fault and not dep:expect(state['vars'][50],int(bool(expected[flag]&(1<<bit))) if bit<8 else 0,'canonical getter result')
     rows=journal['witnesses'];obs=journal['observation'];expect((obs['dropped'],obs['exhausted']),([0,0],False),'no journal loss');expect(len([r for r in rows if r['channel']==0]),state['retired'] if mask&1 else 0,'retirement count')
     if mask&1:
      expected_pcs=list(range(0,pc,3))
      if setter_ran:expected_pcs.append(pc)
      if not fault and not dep:expected_pcs.extend((gpc,gpc+4))
      expect([r['pc'] for r in rows if r['channel']==0],expected_pcs,'complete source retirement PCs')
      for row in (r for r in rows if r['channel']==0):
       expect(row['source']['code_sha256'],sha256(code).hexdigest(),'retirement source identity')
       expect((row['source']['kind'],row['source']['id'],row['slot'],row['slot_generation']),(3,1,0,0),'retirement root identity')
     events=[r['change'] for r in rows if r['channel']==1 and r['pc']==pc and r['change']['domain']=='bitvars']
     expected_events=[] if not mask&2 or not changed else [(flag,seed[flag],expected[flag])]
     expect([(c['field_name'],c['subject'],c['before'],c['after'],c['value_kind'],c['source_sha256']) for c in events],[("byte",i,b,a,0,sha256(raw).hexdigest()) for i,b,a in expected_events],'exact byte delta')
     if mask&1 and not fault and not dep:
      getter=next(r for r in rows if r['channel']==0 and r['pc']==gpc);expect((getter['decoded']['handler_id'],getter['destination'],getter['destination_after']),(114,50,state['vars'][50]),'real getter writeVar witness')
     current=(None if bits is None else bits['values'],state['vars'][50])
     if baseline is None:baseline=deepcopy(current)
     else:expect(current,baseline,'mask invariance')
     reset_receipts=[];reset_input=packet
     for reset in ('software','system'):
      if reset=='software':q.set('scumm-restart',True)
      else:q.reset()
      reset_state,_,reset_bits,reset_packet,reset_journal=capture(q,path,code)
      if reset_bits is not None:
       expect(reset_bits['values'],seed,reset+' restores seed')
       expect((reset_packet['bitvars_epoch'],reset_packet['bitvars_generation']),(reset_input['bitvars_epoch']+1,reset_input['bitvars_generation']+1),reset+' epoch/generation')
       expect((reset_state['bitvars_epoch'],reset_state['bitvars_generation'],reset_state['bitvars_sha256']),(reset_packet['bitvars_epoch'],reset_packet['bitvars_generation'],reset_packet['bitvars_sha256']),reset+' snapshot echo')
      q.run();replay,_,again,replay_packet,replay_journal=capture(q,path,code);expect((replay['status'],replay['fault'],None if again is None else again['values'],replay['vars'][50]),(state['status'],state['fault'],current[0],current[1]),reset+' replay')
      if replay_packet is not None:expect((replay_packet['bitvars_epoch'],replay_packet['bitvars_generation']),(reset_packet['bitvars_epoch'],reset_packet['bitvars_generation']+int(changed)),reset+' replay counters')
      reset_receipts.append({'kind':reset,'state':deepcopy(reset_state),'bitvars':deepcopy(reset_packet),
       'observation':deepcopy(reset_journal['observation']),'witnesses':deepcopy(reset_journal['witnesses']),
       'replay_state':deepcopy(replay),'replay_bitvars':deepcopy(replay_packet),
       'replay_observation':deepcopy(replay_journal['observation']),'replay_witnesses':deepcopy(replay_journal['witnesses'])})
      reset_input=replay_packet
     cases.append({'case':case,'version':0,'dialect':'classic','mask':mask,'opcode':None if getter_only else code[pc],'getter_opcode':code[gpc],'code_hex':code.hex(),'code_sha256':sha256(code).hexdigest(),'catalog_sha256':sha256(raw).hexdigest(),'outcome':'fault' if fault else 'dependency' if dep else 'executed','status':state['status'],'fault':state['fault'],'pc':state['pc'],'retired':state['retired'],'initial_state':deepcopy(before),'initial_bitvars':deepcopy(p0),'state':deepcopy(state),'bitvars':deepcopy(packet),'reset_receipts':reset_receipts,'graph':graph,'observation':deepcopy(obs),'witnesses':deepcopy(rows)})
 expect(sha256_file(a.qemu),binary,'binary unchanged')
 with a.output.open('x') as f:json.dump({'schema':'fdisbull-v0-bitvars-native-1','binary_sha256':binary,'cases':cases,'qualification':'authored 512-byte model, v0 Classic shift profile 0..30; no claim for unsupported shifts'},f,indent=2);f.write('\n')
if __name__=='__main__':main()
