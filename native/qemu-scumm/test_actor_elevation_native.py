#!/usr/bin/env python3
"""Provisional authored v1/v2 elevation oracle; sole guest owner runs later.

Catalog/getter names and dependency reason are proposed, not implemented QOM
claims. Source: script_v2.cpp:1312–1324; actor.h:309–317; actor.cpp:194.
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from events3_composition import load_full_view,compose_events3
from full_actor_composition import compose_full_actors
from actor_elevation_composition import compose_actor_elevation,compose_actor_elevation_scene
from scene_composition import read_candidates
from test_full_actor_native import context_rows
from test_native import QMP,expect,sha256_file


def move(i,v):return bytes((0x1a,i))+int(v&65535).to_bytes(2,'little')

def build(base,version,name):
    prefix=b'';initial=[0,5,0];redraw=False
    if name=='direct_ff':op=bytes.fromhex('3d01ff');expected=-1
    elif name=='direct_128':op=bytes.fromhex('3d0180');expected=-128
    elif name=='unchanged':op=bytes.fromhex('3d0105');expected=5
    elif name=='unchanged_redraw':op=bytes.fromhex('3d0105');expected=5;redraw=True
    elif name=='variable_value':prefix=move(50,256);op=bytes.fromhex('7d0132');expected=0
    elif name=='variable_actor':prefix=move(50,1);op=bytes.fromhex('bd327f');expected=127
    elif name=='both_variable':prefix=move(50,1)+move(51,-129);op=bytes.fromhex('fd3233');expected=127
    elif name in ('bad_actor_set','bad_actor_set_missing'):op=bytes.fromhex('3dff01');expected=None
    elif name in ('bad_actor_get','bad_actor_get_missing'):op=b'';expected=None
    elif name=='missing':op=bytes.fromhex('3d0101');expected=None
    elif name=='get_initial':op=b'';initial[1]=1234;expected=1234
    elif name=='get_variable':prefix=move(50,1);op=b'';initial[1]=1234;expected=1234
    elif name=='get_actor0':op=b'';initial[0]=-77;expected=-77
    else:raise AssertionError(name)
    get=bytes.fromhex('0628ff') if name in ('bad_actor_get','bad_actor_get_missing') else bytes.fromhex('062800') if name=='get_actor0' else bytes.fromhex('862832') if name=='get_variable' else bytes.fromhex('062801')
    code=prefix+op+get+b'\0';ctx=context_rows();ctx['actors'][1]['need_redraw']=redraw
    if name not in ('missing','bad_actor_set_missing','bad_actor_get_missing'):ctx['elevation']=initial
    cat={'schema':'fdisbull-scumm-full-catalog-1','version':version,'dialect':'classic','code_sha256':sha256(code).hexdigest(),'code_size':len(code),'variable_count':128,'cutscene_exit_key':-1,'game_hooks':'none','resources':[],'actor_context':ctx}
    path=base/'catalog.json';path.write_text(json.dumps(cat,sort_keys=True)+'\n');return path,code,len(prefix),len(op),initial,expected,redraw

def capture(q,path,code):
    raw=path.read_bytes();state=json.loads(q.get('scumm-full-state-json'));bank=load_full_view(code,raw,state)
    actor_raw=json.loads(q.get('scumm-full-actors-json'));actors=compose_full_actors(code=code,catalog_bytes=raw,state=state,actors=actor_raw)
    vector=None
    if 'elevation' in json.loads(raw)['actor_context']:
        vector=json.loads(q.get('scumm-full-actor-elevation-json'))
        compose_actor_elevation(code=code,catalog_bytes=raw,state=state,actors=actor_raw,elevation=vector)
    journal_args={'catalog_bytes':raw,'actors':actor_raw,'elevation':vector} if vector is not None else {}
    journal=compose_events3(bank=bank,journal=json.loads(q.get('scumm-events3-json')),scene=state,**journal_args)
    return state,bank,actors,vector,journal

def logical(state,actors,vector):
    return (deepcopy(state['vars']),deepcopy(actors['actors']),None if vector is None else deepcopy(vector['values']))

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--qemu',type=Path,required=True);ap.add_argument('--output',type=Path,required=True);a=ap.parse_args();assert not a.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]);binary=sha256_file(a.qemu);cases=[]
    names=('direct_ff','direct_128','unchanged','unchanged_redraw','variable_value','variable_actor','both_variable','bad_actor_set','bad_actor_get','bad_actor_set_missing','bad_actor_get_missing','missing','get_initial','get_variable','get_actor0')
    for version in (1,2):
     for name in names:
      baseline=None
      for mask in range(4):
       with tempfile.TemporaryDirectory(prefix='scumm-elevation-') as tmp:
        path,code,pc,set_size,initial,expected,initial_redraw=build(Path(tmp),version,name)
        with QMP(a.qemu,version,code,20,full_catalog=path) as q:
         q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
         before,bank,a0,e0,_=capture(q,path,code);graph=read_candidates(q,bank)
         query_pc=pc+set_size;query_node=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==query_pc)
         expect((query_node['effect_domains'],query_node['effect_access'],query_node['subject_operand'],query_node['effect_details']),(['actor','variable'],'write',1,[{'domain':'actor','access':'read','condition':'actor_query','target_operand':1},{'domain':'variable','access':'write','condition':'query_result','target_operand':0}]),'getter graph facts')
         if set_size:
          setter_node=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==pc)
          expect((setter_node['effect_domains'],setter_node['effect_access'],setter_node['subject_operand']),(['actor'],'write',0),'setter graph facts')
         q.run();state,bank,actors,elev,journal=capture(q,path,code)
         negative=name in ('bad_actor_set','bad_actor_get','bad_actor_set_missing','bad_actor_get_missing','missing');fault=6 if name.startswith('bad_actor') else 0;status=5 if fault else 6 if negative else 3
         prefix=2 if name=='both_variable' else 1 if name in ('variable_value','variable_actor','get_variable') else 0
         expect((state['status'],state['fault'],state['pc'],state['retired']),(status,fault,pc if negative else len(code),prefix if negative else prefix+(1 if set_size else 0)+2),'terminal')
         if name=='missing':expect(state['blocked_reason'],'actor_elevation_context_required','provisional missing vector reason')
         if negative:
          expect((actors['actors'],None if elev is None else elev['values']),(a0['actors'],None if e0 is None else e0['values']),'unretired operation is atomic')
         else:
          expect(state['vars'][40],expected,'getter signed result')
          changed=bool(set_size and expected!=initial[1]);expect(actors['actors'][1]['need_redraw'],initial_redraw or changed,'source redraw effect')
          expect(elev['values'][0 if name=='get_actor0' else 1],expected,'current elevation')
         expect((journal['observation']['dropped'],journal['observation']['exhausted']),([0,0],False),'no capture loss')
         witnesses=deepcopy(journal['witnesses']);disasm=[r for r in witnesses if r['channel']==0];expect(len(disasm),state['retired'] if mask&1 else 0,'retired witness count')
         if not negative and mask&1:
          expect(next(r for r in disasm if r['pc']==query_pc)['opcode'],0x86 if name=='get_variable' else 0x06,'getter retirement')
          if set_size:
           setter=next(r for r in disasm if r['pc']==pc);expect(setter['opcode'],code[pc],'exact setter alias')
           if name in ('variable_value','both_variable'):expect(setter['resolved_signed'][1],256 if name=='variable_value' else -129,'full-width elevation operand')
         actor_changes=[r['change'] for r in witnesses if r['channel']==1 and r['pc']==pc and r['change']['domain']=='actor']
         if mask&2 and not negative and set_size:
          expected_changes=[]
          if expected!=initial[1]:
           expected_changes.append((46,1,initial[1],expected))
           if not initial_redraw:expected_changes.append((15,1,0,1))
          expect([(c['field'],c['subject'],c['before'],c['after']) for c in actor_changes],expected_changes,'source-ordered elevation/redraw changes')
         else:expect(actor_changes,[],'no actor setter effects')
         scene=None
         if elev is not None:
          scene=compose_actor_elevation_scene(code=code,catalog_bytes=path.read_bytes(),state=state,actors=json.loads(q.get('scumm-full-actors-json')),elevation=elev,bank=bank,graph=graph,journal=json.loads(q.get('scumm-events3-json')))
          expect([r['elevation'] for r in scene['actors']],elev['values'],'joined actor elevation scene')
          expect(scene['qualification']['static_routes'],'potential','static source is not execution proof')
          expect(scene['observed']['witnesses'],witnesses,'validated scene witnesses')
         current=logical(state,actors,elev);baseline=current if baseline is None else baseline;expect(current,baseline,'mask invariant state')
         for reset in ('software','system'):
          if reset=='software':q.set('scumm-restart',True)
          else:q.reset()
          st,_,ra,re,_=capture(q,path,code);expect(logical(st,ra,re),logical(before,a0,e0),reset+' restores state')
          q.run();st,_,ra,re,_=capture(q,path,code);expect((st['status'],st['fault'],logical(st,ra,re)),(status,fault,current),reset+' replay')
         cases.append(dict(case=name,version=version,dialect='classic',mask=mask,code_hex=code.hex(),code_sha256=sha256(code).hexdigest(),outcome='fault' if fault else 'dependency' if negative else 'executed',status=status,fault=fault,pc=state['pc'],retired=state['retired'],destination=state['vars'][40],elevation=None if elev is None else deepcopy(elev['values']),actor_redraw=actors['actors'][1]['need_redraw'],scene=scene,witnesses=witnesses,passed=True))
    expect(sha256_file(a.qemu),binary,'binary unchanged')
    with a.output.open('x') as f:json.dump(dict(schema='fdisbull-actor-elevation-native-1',binary_sha256=binary,cases=cases,qualification='provisional actor elevation logical state; no rendered redraw claim'),f,indent=2);f.write('\n')
if __name__=='__main__':main()
