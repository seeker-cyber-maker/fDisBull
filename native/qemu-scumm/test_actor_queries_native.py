#!/usr/bin/env python3
"""Independent actor getter fixtures; native guest owner runs this driver.

Expected getter behavior comes from pinned script_v2.cpp:1312-1364,1667,
script_v5.cpp:1251-1314, and object.cpp:1600-1653. This driver is provisional
until the full-profile query dispatcher and pending-reason contract land.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from test_native import QMP, expect, sha256_file
from test_full_actor_native import context_rows
from full_actor_composition import compose_full_actors
from events3_composition import load_full_view
from scene_composition import read_candidates

SCENE_DOMAINS={'actor','object','resource','room','text','verb','control','script','audio','camera','ui'}

def catalog(path,code,version,context,key=-1):
    obj={'schema':'fdisbull-scumm-full-catalog-1','version':version,'dialect':'classic',
         'code_sha256':sha256(code).hexdigest(),'code_size':len(code),'variable_count':128,
         'cutscene_exit_key':key,'game_hooks':'none','resources':[],'actor_context':context}
    path.write_text(json.dumps(obj,sort_keys=True)+'\n');return path.read_bytes()

def state(q):return json.loads(q.get('scumm-full-state-json'))
def actors(q):return json.loads(q.get('scumm-full-actors-json'))

def assert_query_graph(insn,version):
    """Check the source-potential query shape without executing a guest."""
    opcode=insn['opcode']
    if version==0 and opcode in (0x47,0x27):
        expect((insn['effect_domains'],insn['effect_access'],insn['subject_operand']),
               (['actor','variable'],'write',1),'v0 typed actor position metadata')
        expect(insn['effect_details'],[
            {'domain':'actor','access':'read','condition':'typed_actor_position','target_operand':1},
            {'domain':'variable','access':'write','condition':'query_result','target_operand':0}],
            'v0 position query source dependencies')
        return
    if version in (1,2) and opcode in (0x43,0x23,0xa3,0xc3):
        args=insn['args']
        assert len(args)>=2
        # A literal actor ID zero is routed through the v2 actor-zero/object
        # rule. Variable forms remain context-sensitive even if the current
        # variable value happens to resolve to zero.
        fixed_zero=args[1][0]==0 and args[1][1]==0
        if fixed_zero:
            expect((insn['effect_domains'],insn['effect_access'],insn['subject_operand']),
                   (['variable'],'write',0),'fixed-zero position query metadata')
            expect(insn['effect_details'],[
                {'domain':'variable','access':'write','condition':'query_result','target_operand':0}],
                'fixed-zero query result target')
        else:
            expect((insn['effect_domains'],insn['effect_access'],insn['subject_operand']),
                   (['actor','object','resource','variable'],'write',1),'position query metadata')
            expect(insn['effect_details'],[
                {'domain':'actor','access':'read','condition':'actor_or_owner_position','target_operand':1},
                {'domain':'object','access':'read','condition':'object_position','target_operand':1},
                {'domain':'resource','access':'read','condition':'object_obcd_position','target_operand':1},
                {'domain':'variable','access':'write','condition':'query_result','target_operand':0}],
                'position query source dependencies')
        return
    expect((insn['effect_domains'],insn['effect_access'],insn['subject_operand']),
           (['actor','variable'],'write',1),'actor query metadata')
    expect(insn['effect_details'],[{'domain':'actor','access':'read','condition':'actor_query','target_operand':1},{'domain':'variable','access':'write','condition':'query_result','target_operand':0}],'actor getter effects')

def assert_candidate_metadata(insn,candidate):
    expect(candidate['effect_access'],insn['effect_access'],'query scene access')
    expect(candidate['effect_domains'],insn['effect_domains'],'query scene domains')
    expect(candidate['effect_details'],insn.get('effect_details',[]),'query scene details')

def assert_query_candidates(query_nodes,candidates):
    expected={node['source']['pc'] for node in query_nodes
              if any(domain in SCENE_DOMAINS for domain in node['instruction']['effect_domains'])}
    expect(set(candidates),expected,'query scene candidate PCs')

def main():
    p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    args=p.parse_args();assert not args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2])
    binary=sha256_file(args.qemu);results=[]
    # All six v1/v2 read handlers consume destination byte then actor byte.
    cases=[('v12_scalars',v,bytes.fromhex('712801632901562a01032b017b2c01432d01232e0100'),
            {40:9,41:1,42:5,43:1,44:255,45:-7,46:9},3,0,22,8,-1) for v in (1,2)]
    cases += [('v0_zero_coordinates',0,bytes.fromhex('47280027290000'),{40:7,41:-8},3,0,7,3,-1),
      ('v2_zero_coordinates',2,bytes.fromhex('43280023290000'),{40:0,41:0},3,0,7,3,-1),
      ('invalid_room_zero',2,bytes.fromhex('03286300'),{40:0},3,0,4,2,-1),
      ('invalid_actor_fault',2,bytes.fromhex('71286300'),{40:0},5,6,0,0,-1),
      ('wide_actor_object_pending',2,bytes.fromhex('1a320201c3283200'),{40:0,50:258},6,0,4,1,-1),
      ('wide_actor_fault',2,bytes.fromhex('1a320201f1283200'),{40:0,50:258},5,6,4,1,-1),
      ('write_hook',2,bytes.fromhex('710d0100'),{13:27},3,0,4,2,13)]
    for name,version,code,values,status,fault,pc,retired,key in cases:
        for mask in range(4):
            with tempfile.TemporaryDirectory(prefix='scumm-actor-query-') as tmp:
                path=Path(tmp)/'catalog.json';ctx=context_rows()
                ctx['actors'][0].update(x=7,y=-8)
                ctx['actors'][1].update(x=-7,y=9,costume=9,facing=109,moving=5,room=1,walkbox=6)
                if name=='write_hook':ctx['actors'][1]['costume']=4
                encoded=catalog(path,code,version,ctx,key)
                with QMP(args.qemu,version,code,10,full_catalog=path) as q:
                    q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
                    graph=read_candidates(q,load_full_view(code,encoded,state(q)))
                    query_codes={0x71,0x63,0x56,0x03,0x7b,0x43,0x23,0x47,0x27,0xc3,0xf1}
                    query_nodes=[n for n in graph['nodes'] if n['instruction']['opcode'] in query_codes]
                    assert query_nodes
                    for node in query_nodes:assert_query_graph(node['instruction'],version)
                    query_pcs={n['source']['pc'] for n in query_nodes}
                    candidates={c['anchor']['pc']:c for c in graph['scene_candidates'] if c['anchor']['pc'] in query_pcs}
                    assert_query_candidates(query_nodes,candidates)
                    for node in query_nodes:
                        if node['source']['pc'] not in candidates:continue
                        candidate=candidates[node['source']['pc']]
                        assert_candidate_metadata(node['instruction'],candidate)
                    q.run()
                    s=state(q);expect((s['status'],s['fault'],s['pc'],s['retired']),(status,fault,pc,retired),name)
                    if name=='wide_actor_object_pending':
                        expect((s['blocked_reason'],s['pending_position_needs'],s['pending_actor_needs']),
                               ('object_position_context_required',4,0),name+' position dependency')
                    for index,value in values.items():expect(s['vars'][index],value,name+' result')
                    compose_full_actors(code=code,catalog_bytes=encoded,state=s,actors=actors(q))
                    q.set('scumm-restart',True);s=state(q)
                    expect(s['vars'][40:47],[0]*7,name+' reset variables')
                results.append({'case':name,'version':version,'mask':mask,'passed':True})
    expect(sha256_file(args.qemu),binary,'binary unchanged')
    with args.output.open('x') as f:json.dump({'schema':'fdisbull-actor-queries-native-1','binary_sha256':binary,'cases':results},f,indent=2);f.write('\n')
if __name__=='__main__':main()
