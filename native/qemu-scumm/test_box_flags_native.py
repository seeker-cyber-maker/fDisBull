#!/usr/bin/env python3
"""Independent Classic v1/v2 source-backed box flags + walk scene oracle.

Status names and typed SCENE/graph metadata remain provisional until native
wiring is finalized. Source potentials are not execution evidence; snapshots
are current logical geometry and walk intent, not rendered motion.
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
else:sys.path.insert(0,str(HERE.parents[2]/'source/native/qemu-scumm'))
from actor_geometry_composition import compose_actor_geometry,SceneInputError
from actor_snapshot_v2_composition import compose_full_actors_v2
from events3_composition import load_full_view,compose_events3
from resource_context_composition import bind_resource_context
from scene_composition import read_candidates
from test_actor_geometry_native import catalog,room_bytes
from test_native import QMP,expect,sha256_file

WALK=bytes.fromhex('1e01050f');STOP=b'\0'
def move(value):return bytes.fromhex('1a28')+int(value&65535).to_bytes(2,'little')
def program(case):
 prefix=b'';index=0;flag=128;empty=case=='empty';variable=case in ('variable','negative','sentinel_variable','wide256','wide511')
 if case=='same':flag=0
 if case=='clamp':index=1
 if case=='invalid':index=2
 if case in ('sentinel','sentinel_variable'):index=255
 if case=='negative':index=-1
 if case=='wide256':index=256
 if case=='wide511':index=511
 if variable:prefix=move(index)
 op=bytes.fromhex('b0ff80') if case=='badvar_no_context' else bytes((0xb0 if variable else 0x30,40 if variable else index,flag));pc=len(prefix)
 return prefix+op+WALK+STOP,pc,index,flag,empty

def branch_program(value):
 # VAR40==1 selects invisible box; the other route keeps it visible.
 return bytes.fromhex('1a28')+value.to_bytes(2,'little')+bytes.fromhex('482801000600300080180300300000')+WALK+STOP

def capture(q,code,path):
 raw=path.read_bytes();state=json.loads(q.get('scumm-full-state-json'));bank,res=bind_resource_context(catalog_bytes=raw,state=state,wrapper=json.loads(q.get('scumm-full-resource-context-json')),bank=load_full_view(code,raw,state))
 raw_actor=json.loads(q.get('scumm-full-actors-json'));actor=compose_full_actors_v2(code=code,catalog_bytes=raw,state=state,actors=raw_actor)
 native=None;geometry=None
 if 'geometry' in json.loads(raw)['actor_context']:
  native=json.loads(q.get('scumm-full-actor-geometry-json'));geometry=compose_actor_geometry(catalog_bytes=raw,state=state,bank=bank,actor_snapshot=actor,geometry=native)
 raw_journal=json.loads(q.get('scumm-events3-json'));kwargs={'catalog_bytes':raw,'actors':raw_actor,'geometry':native} if native is not None else {}
 journal=compose_events3(bank=bank,journal=raw_journal,scene=state,**kwargs)
 if native is not None and any(r.get('channel')==1 and r.get('change',{}).get('domain')=='geometry' for r in raw_journal['records']):
  for kind in ('missing','tampered'):
   bad=deepcopy(native);bad['actor_geometry_sha256']='0'*64
   try:compose_events3(bank=bank,journal=raw_journal,scene=state,**({} if kind=='missing' else {'catalog_bytes':raw,'actors':raw_actor,'geometry':bad}))
   except SceneInputError:pass
   else:raise AssertionError(kind+' geometry checkpoint accepted')
 return state,bank,actor,geometry,native,res,journal

def logical(actor,geometry,res):return (deepcopy(actor['actors']),None if geometry is None else deepcopy(geometry['flags']),deepcopy(res['resources']))

def main():
 p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True);args=p.parse_args();binary=sha256_file(args.qemu);cases=[]
 for version in (1,2):
  for case in ('direct','variable','same','clamp','sentinel','sentinel_variable','invalid','negative','wide256','wide511','empty','no_context','badvar_no_context'):
   baseline=None
   for mask in range(4):
    with tempfile.TemporaryDirectory(prefix='boxflags-') as td:
     base=Path(td);code,pc,index,flag,empty=program(case);source=room_bytes(empty=empty);path=catalog(base,version,code,source)
     if case in ('no_context','badvar_no_context'):
      cat=json.loads(path.read_bytes());del cat['actor_context']['geometry'];path.write_text(json.dumps(cat,sort_keys=True)+'\n')
     raw=path.read_bytes()
     with QMP(args.qemu,version,code,40,full_catalog=path) as q:
      q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096);initial,bank,a0,g0,_,r0,_=capture(q,code,path);graph=read_candidates(q,bank)
      node=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==pc);expect((node['opcode'],node['handler_id'],node['size']),(code[pc],71,3),'canonical setBoxFlags')
      expect((node['effect_domains'],node['effect_access'],node['subject_operand'],node['execution_support'],node['effect_details']),(['geometry','resource'],'write',0,'context_required' if case in ('no_context','badvar_no_context') else 'conditional',[{'domain':'geometry','access':'read_write','condition':'box_flags','target_operand':0},{'domain':'resource','access':'read','condition':'room_geometry'}]),'source potential metadata')
      q.run();state,bank,actor,geometry,native,res,journal=capture(q,code,path);blocked=case in ('invalid','negative','wide256','wide511','empty','no_context');fault=case=='badvar_no_context';prefix=pc//4
      expect((state['status'],state['fault'],state['pc'],state['retired']),(5,5,pc,prefix) if fault else (6,0,pc,prefix) if blocked else (3,0,len(code),prefix+3),'box flags terminal (fault provisional)')
      wantflags=None if case in ('no_context','badvar_no_context') else [] if empty else [0 if blocked or case in ('same','sentinel','sentinel_variable') else 128]
      if blocked:expect(state['blocked_reason'],'box_flags_context_required' if case=='no_context' else 'box_flags_range_required','precise dependency')
      expect(None if geometry is None else geometry['flags'],wantflags,'current logical geometry flags');expect(res['resources'],r0['resources'],'resource state unchanged');expect(sha256((base/'room.bin').read_bytes()).digest(),sha256(source).digest(),'immutable room bytes')
      if not blocked and not fault:
       target=actor['actors'][1];want=(5,15,255) if wantflags==[128] else (10,15,0)
       expect((target['walk_dest_x'],target['walk_dest_y'],target['walk_dest_box']),want,'actual walk consumes mutated flags')
      else:expect(actor['actors'],a0['actors'],'fault preserves actors')
      rows=journal['witnesses'];obs=journal['observation'];expect((obs['dropped'],obs['exhausted']),([0,0],False),'no event loss');expect(len([x for x in rows if x['channel']==0]),state['retired'] if mask&1 else 0,'actual retirements')
      if mask&1 and not blocked and not fault:
       row=next(x for x in rows if x['channel']==0 and x['pc']==pc);expect(row['resolved_signed'],[index,flag],'full source operands')
      changes=[x['change'] for x in rows if x['channel']==1 and x['pc']==pc and x['change']['domain']=='geometry']
      expected_changes=[(1,0,0,128)] if mask&2 and not blocked and not fault and wantflags==[128] else []
      expect([(x['field'],x['subject'],x['before'],x['after']) for x in changes],expected_changes,'typed selected physical box flag change')
      for change in changes:expect((change['source_id'],change['source_sha256']),(native['resource_view_id'],native['resource_sha256']),'verified room source provenance')
      if native is not None:
       bad=deepcopy(native);bad['flags']=[((bad['flags'][0]^1)&255)] if bad['flags'] else [1]
       try:compose_actor_geometry(catalog_bytes=raw,state=state,bank=bank,actor_snapshot=actor,geometry=bad)
       except SceneInputError:pass
       else:raise AssertionError('altered geometry accepted')
      current=logical(actor,geometry,res)
      if baseline is None:baseline=deepcopy(current)
      else:expect(current,baseline,'mask invariant logical state')
      for reset in ('software','system'):
       if reset=='software':q.set('scumm-restart',True)
       else:q.reset()
       _,_,ar,gr,_,rr,_=capture(q,code,path);expect(logical(ar,gr,rr),logical(a0,g0,r0),reset+' initial geometry and actor')
       q.run();again,_,ar,gr,_,rr,_=capture(q,code,path);expect((again['status'],again['fault'],logical(ar,gr,rr)),(state['status'],state['fault'],current),reset+' replay')
      cases.append(dict(case=case,version=version,dialect='classic',mask=mask,opcode=code[pc],code_hex=code.hex(),code_sha256=sha256(code).hexdigest(),catalog_sha256=sha256(raw).hexdigest(),outcome='fault' if fault else 'dependency' if blocked else 'executed',status=state['status'],fault=state['fault'],pc=state['pc'],retired=state['retired'],graph=graph,state=deepcopy(state),geometry=native,actors=deepcopy(actor),resources=deepcopy(res),observation=deepcopy(obs),witnesses=deepcopy(rows)))
 for version in (1,2):
  for choice in (0,1):
   baseline=None
   for mask in range(4):
    with tempfile.TemporaryDirectory(prefix='boxflags-branch-') as td:
     base=Path(td);code=branch_program(choice);source=room_bytes();path=catalog(base,version,code,source);raw=path.read_bytes()
     with QMP(args.qemu,version,code,40,full_catalog=path) as q:
      q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096);initial,bank,a0,g0,_,r0,_=capture(q,code,path);graph=read_candidates(q,bank)
      branch=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==4)
      expect({x['pc'] for x in branch['successors'] if x['kind'] in ('true','false')},{10,16},'both static branch routes')
      expect({10,16}<={n['source']['pc'] for n in graph['nodes'] if n['instruction']['handler_id']==71},True,'both parsed box writes')
      q.run();state,bank,actor,geometry,native,res,journal=capture(q,code,path)
      expected_flags=[128 if choice else 0];target=actor['actors'][1];want=(5,15,255) if choice else (10,15,0)
      expect((state['status'],state['fault'],state['pc'],state['retired'],state['vars'][40]),(3,0,len(code),6 if choice else 5,choice),'selected native branch terminal')
      expect((geometry['flags'],target['walk_dest_x'],target['walk_dest_y'],target['walk_dest_box']),(expected_flags,*want),'native logical scene from selected route')
      expect(res['resources'],r0['resources'],'branch resource unchanged');expect(sha256((base/'room.bin').read_bytes()).digest(),sha256(source).digest(),'branch source bytes unchanged')
      rows=journal['witnesses'];obs=journal['observation'];expect((obs['dropped'],obs['exhausted']),([0,0],False),'branch no event loss');expect(len([x for x in rows if x['channel']==0]),state['retired'] if mask&1 else 0,'branch actual retirements')
      if mask&1:
       witness=next(x for x in rows if x['channel']==0 and x['pc']==4);expect((witness['branch_taken'],witness['next_pc']),(False,10) if choice else (True,16),'observed branch frontier')
      changes=[x['change'] for x in rows if x['channel']==1 and x['change']['domain']=='geometry']
      expect([(x['field'],x['subject'],x['before'],x['after']) for x in changes],[(1,0,0,128)] if choice and mask&2 else [],'selected branch typed geometry effect')
      current=logical(actor,geometry,res)
      if baseline is None:baseline=deepcopy(current)
      else:expect(current,baseline,'branch mask invariant')
      for reset in ('software','system'):
       if reset=='software':q.set('scumm-restart',True)
       else:q.reset()
       _,_,ar,gr,_,rr,_=capture(q,code,path);expect(logical(ar,gr,rr),logical(a0,g0,r0),reset+' branch initial')
       q.run();again,_,ar,gr,_,rr,_=capture(q,code,path);expect((again['status'],again['fault'],logical(ar,gr,rr)),(3,0,current),reset+' branch replay')
      cases.append(dict(case='branch',choice=choice,version=version,dialect='classic',mask=mask,code_hex=code.hex(),code_sha256=sha256(code).hexdigest(),catalog_sha256=sha256(raw).hexdigest(),outcome='executed',status=state['status'],fault=state['fault'],pc=state['pc'],retired=state['retired'],graph=graph,state=deepcopy(state),geometry=native,actors=deepcopy(actor),resources=deepcopy(res),observation=deepcopy(obs),witnesses=deepcopy(rows)))
 expect(sha256_file(args.qemu),binary,'candidate bytes unchanged')
 with args.output.open('x') as f:json.dump(dict(schema='fdisbull-set-box-flags-native-1',binary_sha256=binary,cases=cases),f,indent=2);f.write('\n')
if __name__=='__main__':main()
