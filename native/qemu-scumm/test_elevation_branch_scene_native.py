#!/usr/bin/env python3
"""CPU-derived elevation branch and current scene; guest execution by owner only."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from actor_elevation_composition import compose_actor_elevation_scene, SceneInputError
from scene_composition import read_candidates
from test_actor_elevation_native import capture, logical
from test_full_actor_native import context_rows
from test_native import QMP, expect, sha256_file

# GET elevation actor1 -> var40; compare with 7, branch to two off-room actor walks.
CODE=bytes.fromhex('062801 482807000700 1e010b16 180400 1e016363 00')

def main():
    p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    assert not a.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]);binary=sha256_file(a.qemu);cases=[]
    for version in (1,2):
     for value in (7,8):
      baseline=None
      for mask in range(4):
       with tempfile.TemporaryDirectory(prefix='scumm-elevation-scene-') as tmp:
        ctx=context_rows();ctx['elevation']=[0,value,0]
        cat={'schema':'fdisbull-scumm-full-catalog-1','version':version,'dialect':'classic','code_sha256':sha256(CODE).hexdigest(),'code_size':len(CODE),'variable_count':128,'cutscene_exit_key':-1,'game_hooks':'none','resources':[],'actor_context':ctx}
        path=Path(tmp)/'catalog.json';path.write_text(json.dumps(cat,sort_keys=True)+'\n');raw=path.read_bytes()
        with QMP(a.qemu,version,CODE,20,full_catalog=path) as q:
         q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
         before,bank,actors0,elev0,_=capture(q,path,CODE);initial=logical(before,actors0,elev0);old_elev=deepcopy(elev0)
         graph=read_candidates(q,bank);branch=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==3)
         expect({e['pc'] for e in branch['successors'] if e['kind'] in ('true','false')},{9,16},'both static branch successors')
         places={c['anchor']['pc'] for c in graph['scene_candidates'] if 'actor' in c['effect_domains']}
         expect({0,9,16}<=places,True,'getter and both off-room walk potentials')
         q.run();state,bank,actors,elev,journal=capture(q,path,CODE)
         actor_raw=json.loads(q.get('scumm-full-actors-json'));raw_journal=json.loads(q.get('scumm-events3-json'))
         scene=compose_actor_elevation_scene(code=CODE,catalog_bytes=raw,state=state,actors=actor_raw,elevation=elev,bank=bank,graph=graph,journal=raw_journal)
         chosen=value==7;expect((state['status'],state['fault'],state['pc'],state['retired']),(3,0,len(CODE),5 if chosen else 4),'selected path terminal')
         expect((state['vars'][40],scene['actors'][1]['elevation'],scene['actors'][1]['x'],scene['actors'][1]['y']),(value,value,11 if chosen else 99,22 if chosen else 99),'CPU selected current scene')
         rows=journal['witnesses'];expect((journal['observation']['dropped'],journal['observation']['exhausted']),([0,0],False),'no observation loss')
         retired=[r for r in rows if r['channel']==0];expect(len(retired),state['retired'] if mask&1 else 0,'capture-dependent retirement evidence')
         if mask&1:
          decision=next(r for r in retired if r['pc']==3);expect((decision['branch_taken'],decision['next_pc']),(not chosen,16 if not chosen else 9),'actual source branch')
          pcs={r['pc'] for r in retired};expect((9 in pcs,16 in pcs),(chosen,not chosen),'only selected off-room walk retired')
         try:compose_actor_elevation_scene(code=CODE,catalog_bytes=raw,state=state,actors=actor_raw,elevation=old_elev,bank=bank,graph=graph,journal=raw_journal)
         except SceneInputError:pass
         else:raise AssertionError('mixed checkpoint admitted')
         current=logical(state,actors,elev);baseline=deepcopy(current) if baseline is None else baseline;expect(current,baseline,'mask invariant scene')
         for reset in ('software','system'):
          q.set('scumm-restart',True) if reset=='software' else q.reset()
          st,_,act,ev,_=capture(q,path,CODE);expect(logical(st,act,ev),initial,reset+' restores current state')
          q.run();st,_,act,ev,_=capture(q,path,CODE);expect((st['status'],st['fault'],logical(st,act,ev)),(3,0,current),reset+' replays selected scene')
         cases.append(dict(version=version,dialect='classic',value=value,mask=mask,code_hex=CODE.hex(),code_sha256=sha256(CODE).hexdigest(),outcome='executed',status=state['status'],fault=state['fault'],retired=state['retired'],graph=graph,scene=scene,witnesses=deepcopy(rows),passed=True))
    expect(sha256_file(a.qemu),binary,'binary unchanged')
    with a.output.open('x') as f:json.dump(dict(schema='fdisbull-elevation-branch-scene-native-1',binary_sha256=binary,cases=cases,qualification='authored logical scene; static paths are potentials, rendering is not claimed'),f,indent=2);f.write('\n')
if __name__=='__main__':main()
