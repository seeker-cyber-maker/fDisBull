#!/usr/bin/env python3
"""Provisional RoomOps color/source scene driver; guest owner executes later.

The room getter, metadata and index-gate reason are provisional until shared
wiring establishes them. Selector1 is covered by test_camera_native.py.
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from events3_composition import load_full_view,compose_events3,SceneInputError
from full_actor_composition import compose_full_actors
from room_owned_composition import compose_room_owned,PROFILE,I32,U32,U8,ARRAYS
from room_owned_scene_composition import compose_room_scene
from scene_composition import read_candidates
from test_full_actor_native import context_rows
from test_native import QMP,expect,sha256_file

def move(i,v):return bytes((0x1a,i))+int(v&65535).to_bytes(2,'little')
def add(i,v):return bytes((0x5a,i))+int(v&65535).to_bytes(2,'little')
def initial_room():
    row={k:0 for k in I32+U32+U8};row.update({k:[0]*n for k,(n,_) in ARRAYS.items()});row['room_palette']=[i for i in range(256)];row['main_top'][0]=65535
    return dict(profile=PROFILE,game='maniac',**row)

def make(base,version,name,opcode):
    actor=context_rows();actor['game']='maniac';prefix=b'';a,b=10,11
    if name=='wide':prefix=move(50,32767)+add(50,32767)+add(50,3)+move(51,11);a=65537
    elif name=='negative':prefix=move(50,-129)+move(51,11);a=-129
    elif name=='wide_b':prefix=move(50,10)+move(51,32767)+add(51,32767)+add(51,3);b=65537
    elif name=='index_negative':prefix=move(50,10)+move(51,-1);b=-1
    elif name=='index_256':prefix=move(50,10)+move(51,256);b=256
    elif opcode&0xc0:prefix=move(50,10)+move(51,11)
    if name=='default_badvar':op=bytes((0xb3,255,11,31))
    else:op=bytes((opcode,50 if opcode&0x80 else 10,51 if opcode&0x40 else 11,({'default':31,'default_zero':0,'default_high':0xe0}.get(name,2))))
    code=prefix+op+b'\0';cat={'schema':'fdisbull-scumm-full-catalog-1','version':version,'dialect':'classic','code_sha256':sha256(code).hexdigest(),'code_size':len(code),'variable_count':128,'cutscene_exit_key':-1,'game_hooks':'none','resources':[]}
    if name=='missing_room':cat['actor_context']=actor
    elif name not in ('default','default_zero','default_high','default_badvar','missing_actor'):
        room=initial_room()
        if name=='unchanged':
            room['full_redraw']=1
            if version==1:room['room_palette'][0:3]=[255,a,b]
            else:room['room_palette'][b]=a
        cat.update(actor_context=actor,room_context=room)
    path=base/'catalog.json';path.write_text(json.dumps(cat,sort_keys=True)+'\n');return path,code,len(prefix),a,b

def capture(q,path,code,has_room):
    raw=path.read_bytes();state=json.loads(q.get('scumm-full-state-json'));bank=load_full_view(code,raw,state);journal_raw=json.loads(q.get('scumm-events3-json'))
    if not has_room:
        actors=json.loads(q.get('scumm-full-actors-json')) if 'actor_context' in json.loads(raw) else None
        if actors is not None:compose_full_actors(code=code,catalog_bytes=raw,state=state,actors=actors)
        journal=compose_events3(bank=bank,journal=journal_raw,scene=state)
        return state,bank,actors,None,journal,journal_raw
    actors=json.loads(q.get('scumm-full-actors-json'));room=json.loads(q.get('scumm-full-room-owned-json'))
    compose_full_actors(code=code,catalog_bytes=raw,state=state,actors=actors);compose_room_owned(code=code,catalog_bytes=raw,state=state,actors=actors,room=room)
    journal=compose_events3(bank=bank,journal=journal_raw,scene=state,catalog_bytes=raw,actors=actors,room=room)
    return state,bank,actors,room,journal,journal_raw

def main():
    p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True);args=p.parse_args();assert not args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]);binary=sha256_file(args.qemu);cases=[]
    for version in (1,2):
     matrix=[('alias',op) for op in (0x33,0x73,0xb3,0xf3)]+[('wide',0xf3),('negative',0xf3),('unchanged',0x33),('default_badvar',0xb3),('missing_room',0x33),('missing_actor',0x33)]+[('default',op) for op in (0x33,0x73,0xb3,0xf3)]+[('default_zero',0xf3),('default_high',0xf3)]
     if version==1:matrix += [('wide_b',0xf3)]
     if version==2:matrix += [('index_negative',0xf3),('index_256',0xf3)]
     for name,opcode in matrix:
      baseline=None
      for mask in range(4):
       with tempfile.TemporaryDirectory(prefix='scumm-room-color-') as tmp:
        path,code,pc,a,b=make(Path(tmp),version,name,opcode);raw=path.read_bytes();has_room=name not in ('default','default_zero','default_high','default_badvar','missing_room','missing_actor')
        with QMP(args.qemu,version,code,30,full_catalog=path) as q:
         q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
         before,bank,actors0,room0,_,_=capture(q,path,code,has_room);graph=read_candidates(q,bank);node=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==pc)
         expect(node['opcode'],opcode,'exact source alias')
         if name in ('default','default_zero','default_high','default_badvar'):
          expect((node['effect_domains'],node['effect_access'],node['subject_operand'],node['execution_support']),(['none'],'none',None,'implemented'),'source no-op metadata')
          expect([c for c in graph['scene_candidates'] if c['anchor']['pc']==pc],[],'no-op has no scene potential')
         else:
          expect((node['effect_domains'],node['effect_access'],node['effect_details'],node['subject_operand'],node['execution_support']),(['room'],'write',[{'domain':'room','access':'write','condition':'room_palette'}],None,'conditional' if has_room else 'context_required'),'source color metadata and support')
          expect(len([c for c in graph['scene_candidates'] if c['anchor']['pc']==pc and c['effect_domains']==['room']]),1,'room palette scene potential')
         q.run();state,bank,actors,room,journal,raw_journal=capture(q,path,code,has_room);negative=name.startswith('index_') or name in ('default_badvar','missing_room','missing_actor')
         prefix=pc//4;expect((state['status'],state['fault'],state['pc'],state['retired']),((5,5,pc,prefix) if name=='default_badvar' else (6,0,pc,prefix) if negative else (3,0,len(code),prefix+2)),'terminal and retirement')
         if name.startswith('index_'):expect(state['blocked_reason'],'room_color_palette_index_required','bounded native palette-index policy')
         if name in ('missing_room','missing_actor'):expect(state['blocked_reason'],'room_color_context_required','missing room context reason')
         if negative and actors is not None:expect(actors['actors'],actors0['actors'],'blocked operation preserves actor snapshot')
         if has_room:
          expected=deepcopy(room0['state'])
          if not negative:
           palette=expected['room_palette']
           if version==1:palette[0:3]=[255,a&255,b&255]
           else:palette[b]=a&255
           expected['full_redraw']=1
          expect(room['state'],expected,'source palette and redraw')
          scene=compose_room_scene(code=code,catalog_bytes=raw,state=state,actors=actors,room=room,bank=bank,graph=graph,journal=raw_journal)
          expect(scene['room']['state'],expected,'current CPU-derived room scene');expect(scene['actors'],actors['actors'],'current bound actor scene')
          forged=deepcopy(room);forged['state']['room_palette'][255]^=1
          for invalid in (forged,room0):
           try:compose_room_owned(code=code,catalog_bytes=raw,state=state,actors=actors,room=invalid)
           except SceneInputError:pass
           else:raise AssertionError('tampered or stale room snapshot accepted')
         else:scene=None
         rows=journal['witnesses'];retired=[r for r in rows if r['channel']==0];expect(len(retired),state['retired'] if mask&1 else 0,'retired witnesses')
         room_changes=[w['change'] for w in rows if w['channel']==1 and w['pc']==pc and w['change']['domain']=='room']
         expected_events=[]
         if has_room and not negative and mask&2:
          prior=room0['state'];after=room['state'];indices=(0,1,2) if version==1 else (b,)
          for index in indices:
           old,new=prior['room_palette'][index],after['room_palette'][index]
           if old!=new:expected_events.append((4,index,old,new))
          if prior['full_redraw']!=after['full_redraw']:expected_events.append((5,0,prior['full_redraw'],after['full_redraw']))
         expect([(v['field'],v['subject'],v['before'],v['after']) for v in room_changes],expected_events,'ordered typed room changes')
         for v in room_changes:expect((v['value_kind'],v['source_id'],v['source_sha256']),(0,0,sha256(raw).hexdigest()),'room event catalog identity')
         if name.startswith('default'):expect([w for w in rows if w['channel']==1 and w['pc']==pc],[],'default selector emits no SCENE event')
         expect([w for w in rows if w['channel']==1 and w['pc']==pc and w['change']['domain']=='control' and w['change']['field']==2],[],'no duplicate legacy redraw projection')
         if mask&1 and not negative:
          r=next(x for x in retired if x['pc']==pc);expect(r['opcode'],opcode,'retired alias')
          if name=='wide':expect(r['resolved_signed'][0],65537,'full-width source variable')
          if name=='wide_b':expect(r['resolved_signed'][1],65537,'full-width source second variable')
          if name in ('default_zero','default_high'):expect(r['resolved_signed'][:2],[10,11],'both no-op operands resolve from variables')
         expect((journal['observation']['dropped'],journal['observation']['exhausted']),([0,0],False),'no capture loss')
         logical=(deepcopy(state['vars']),None if room is None else deepcopy(room['state']),None if actors is None else deepcopy(actors['actors']));baseline=deepcopy(logical) if baseline is None else baseline;expect(logical,baseline,'mask invariant logical state')
         for reset in ('software','system'):
          q.set('scumm-restart',True) if reset=='software' else q.reset();st,_,act,r,_,_=capture(q,path,code,has_room);expect((st['vars'],None if r is None else r['state'],None if act is None else act['actors']),(before['vars'],None if room0 is None else room0['state'],None if actors0 is None else actors0['actors']),reset+' restores');q.run();st,_,act,r,_,_=capture(q,path,code,has_room);expect((st['status'],st['fault'],st['pc'],st['retired']),(state['status'],state['fault'],state['pc'],state['retired']),reset+' terminal');expect((st['vars'],None if r is None else r['state'],None if act is None else act['actors']),logical,reset+' replays')
         cases.append(dict(version=version,dialect='classic',case=name,opcode=opcode,mask=mask,code_hex=code.hex(),code_sha256=sha256(code).hexdigest(),outcome='fault' if name=='default_badvar' else 'dependency' if negative else 'executed',status=state['status'],fault=state['fault'],pc=state['pc'],retired=state['retired'],catalog_sha256=sha256(raw).hexdigest(),graph=graph,scene=scene,witnesses=deepcopy(rows),passed=True))
    expect(sha256_file(args.qemu),binary,'binary unchanged')
    with args.output.open('x') as f:json.dump(dict(schema='fdisbull-room-color-native-1',binary_sha256=binary,cases=cases,qualification='authored room logical state; index gate is native safety policy; rendering and full room transition not established'),f,indent=2);f.write('\n')
if __name__=='__main__':main()
