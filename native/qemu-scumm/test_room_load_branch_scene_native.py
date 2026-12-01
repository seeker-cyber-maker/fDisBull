#!/usr/bin/env python3
"""CPU-parsed conditional LOADROOM scene, with one bounded transition dependency.

The VM owns decoding, branch selection, execution and state; this fixture
only composes validated source facts and snapshots. Guest owner runs later.
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from room_owned_scene_composition import compose_room_scene
from scene_composition import read_candidates
from test_room_load_same_native import make,capture,logical
from test_native import QMP,expect,sha256_file

# VAR40=1/0; compare to 1. Equal arm LOADROOM 2, then jump past
# unequal arm LOADROOM 3. Live catalog's current room is 2.
def script(value):return bytes.fromhex('1a28')+value.to_bytes(2,'little')+bytes.fromhex('482801000500 7202 180200 7203 00')

def main():
 p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True);args=p.parse_args();assert not args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]);binary=sha256_file(args.qemu);cases=[]
 for version in (1,2):
  for value in (1,0):
   baseline=None
   for mask in range(4):
    with tempfile.TemporaryDirectory(prefix='room-load-branch-') as tmp:
     path,_,_,_,_=make(Path(tmp),version,'same2_direct');code=script(value);cat=json.loads(path.read_bytes());cat['code_size']=len(code);cat['code_sha256']=sha256(code).hexdigest();path.write_text(json.dumps(cat,sort_keys=True)+'\n');raw=path.read_bytes()
     with QMP(args.qemu,version,code,30,full_catalog=path) as q:
      q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
      before,bank,a0,r0,res0,_,_=capture(q,path,code);graph=read_candidates(q,bank)
      branch=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==4)
      expect({e['pc'] for e in branch['successors'] if e['kind'] in ('true','false')},{10,15},'both static branch successors')
      expect({10,15}<={c['anchor']['pc'] for c in graph['scene_candidates'] if 'room' in c['effect_domains']},True,'both LOADROOM potentials')
      q.run();state,bank,actors,room,res,journal,raw_journal=capture(q,path,code);chosen=value==1
      expect((state['status'],state['fault'],state['pc'],state['retired']),(3,0,len(code),5) if chosen else (6,0,15,2),'CPU-selected terminal')
      if not chosen:
       expect(state['blocked_reason'],'room_transition_required','nonretired alternate room transition');expect((state.get('room_load_target_known'),state.get('room_load_target')),(True,3),'blocked target diagnostic')
      else:expect(('room_load_target_known' in state or 'room_load_target' in state),False,'STOP clears prior target diagnostic')
      expect((state['vars'][40],room['current_room'],room['state']['full_redraw']),(value,2,1 if chosen else 0),'current selected logical room state')
      expect((actors['actors'],res['resources']),(a0['actors'],res0['resources']),'no actor or resource transition')
      scene=compose_room_scene(code=code,catalog_bytes=raw,state=state,actors=actors,room=room,bank=bank,graph=graph,journal=raw_journal)
      expect((scene['room']['state']['full_redraw'],scene['qualification']['static_routes']),(1 if chosen else 0,'potential'),'current scene distinct from static possibilities')
      rows=journal['witnesses'];retired=[r for r in rows if r['channel']==0];expect(len(retired),state['retired'] if mask&1 else 0,'actual retirement witnesses')
      if mask&1:
       decision=next(r for r in retired if r['pc']==4);expect((decision['branch_taken'],decision['next_pc']),(not chosen,15 if not chosen else 10),'native selected branch')
       pcs={r['pc'] for r in retired};expect((10 in pcs,15 in pcs),(chosen,False),'selected success only; blocked load never retires')
      changes=[r['change'] for r in rows if r['channel']==1 and r['change']['domain']=='room'];want=[(5,0,0,1)] if chosen and mask&2 else []
      expect([(c['field'],c['subject'],c['before'],c['after']) for c in changes],want,'only source room redraw')
      for c in changes:expect((c['source_id'],c['source_sha256']),(0,sha256(raw).hexdigest()),'catalog provenance')
      expect((journal['observation']['dropped'],journal['observation']['exhausted']),([0,0],False),'no observation loss')
      current=logical(state,actors,room,res);baseline=deepcopy(current) if baseline is None else baseline;expect(current,baseline,'mask invariant scene')
      for reset in ('software','system'):
       q.set('scumm-restart',True) if reset=='software' else q.reset();st,_,act,rr,rs,_,_=capture(q,path,code);expect(logical(st,act,rr,rs),logical(before,a0,r0,res0),reset+' restored');q.run();st,_,act,rr,rs,_,_=capture(q,path,code);expect((st['status'],st['fault'],st['pc'],st['retired']),(state['status'],state['fault'],state['pc'],state['retired']),reset+' terminal');expect(logical(st,act,rr,rs),current,reset+' replay')
      cases.append(dict(version=version,dialect='classic',value=value,mask=mask,code_hex=code.hex(),code_sha256=sha256(code).hexdigest(),catalog_sha256=sha256(raw).hexdigest(),outcome='executed' if chosen else 'dependency',status=state['status'],fault=state['fault'],pc=state['pc'],retired=state['retired'],graph=graph,scene=scene,witnesses=deepcopy(rows),passed=True))
 expect(sha256_file(args.qemu),binary,'binary unchanged')
 with args.output.open('x') as f:json.dump(dict(schema='fdisbull-room-load-branch-scene-native-1',binary_sha256=binary,cases=cases,qualification='authored branch potentials and current logical scene; no rendered or completed room transition claim'),f,indent=2);f.write('\n')
if __name__=='__main__':main()
