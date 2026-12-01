#!/usr/bin/env python3
"""Provisional native same-room LOADROOM logical-scene fixture.

Pinned script_v5.cpp:1780-1822 o5_loadRoom, v1/v2 SMALL_HEADER: compare
the full resolved room to live current room, skip startScene when equal, then
assign full redraw. V0 o_loadRoom is a distinct resource operation. No render
is claimed; different-room and unresolved contexts remain dependencies.
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from events3_composition import load_full_view,compose_events3
from full_actor_composition import compose_full_actors
from resource_context_composition import bind_resource_context
from room_owned_composition import compose_room_owned,SceneInputError
from room_owned_scene_composition import compose_room_scene
from scene_composition import read_candidates
from test_full_actor_native import context_rows
from test_room_color_native import initial_room,move,add
from test_native import QMP,expect,sha256_file

def make(base,version,name):
    room=0 if name in ('same0_direct','same0_var','different0','wide0') else 255 if name in ('same255_direct','same255_var') else 2
    game='zak' if name=='same2_var_zak' else 'maniac'
    actor=context_rows();actor['game']=game;actor['current_room']=room;prefix=b'';target=room;opcode=0x72
    if name in ('same0_var','same2_var','same2_var_zak','same255_var','wide0','wide2','negative'):
        opcode=0xf2
        if name in ('same2_var','same2_var_zak'):prefix=move(50,2)
        elif name=='same255_var':prefix=move(50,255)
        elif name=='wide0':prefix=move(50,32767)+add(50,32767)+add(50,2);target=65536
        elif name=='wide2':prefix=move(50,32767)+add(50,32767)+add(50,4);target=65538
        elif name=='negative':prefix=move(50,-1);target=-1
    elif name in ('different','different_missing_room'):target=3
    elif name=='different0':target=1
    elif name=='to_zero':target=0
    elif name=='badvar':opcode=0xf2
    op=bytes((opcode,255 if name=='badvar' else 50 if opcode==0xf2 else target));code=prefix+op+b'\0'
    cat={'schema':'fdisbull-scumm-full-catalog-1','version':version,'dialect':'classic','code_sha256':sha256(code).hexdigest(),'code_size':len(code),'variable_count':128,'cutscene_exit_key':-1,'game_hooks':'none','resources':[]}
    # A resident, source-bound sentinel room resource proves the fast path does
    # not change native resource residency/locking; it is authored data.
    data=b'authored-room-resource';(base/'room.bin').write_bytes(data)
    rows={'costume':[],'room':[dict(id=2,backing='available',size=len(data),sha256=sha256(data).hexdigest(),path='room.bin',initial_resident=True,initial_locked=True)],'script':[],'sound':[]}
    cat['resource_context']={'schema':'fdisbull-scumm-full-resources-1','game':'maniac' if game=='maniac' else 'other','tables':{k:{'count':256 if k=='room' else 0,'bounds_known':k=='room','entries_complete':False,'rows':v} for k,v in rows.items()},'script_aliases':[]}
    if name!='missing_actor':
        if name=='unknown_room':actor['room_known']=False
        cat['actor_context']=actor
    if name not in ('missing_actor','unknown_room','missing_room','different_missing_room'):
        r=initial_room();r['game']=game;r['full_redraw']=int(name=='already_redraw');cat['room_context']=r
    path=base/'catalog.json';path.write_text(json.dumps(cat,sort_keys=True)+'\n');return path,code,len(prefix),target,room

def capture(q,path,code):
    raw=path.read_bytes();cat=json.loads(raw);state=json.loads(q.get('scumm-full-state-json'));bank=load_full_view(code,raw,state)
    bank,resource=bind_resource_context(catalog_bytes=raw,state=state,wrapper=json.loads(q.get('scumm-full-resource-context-json')),bank=bank)
    actors=json.loads(q.get('scumm-full-actors-json')) if 'actor_context' in cat else None
    if actors is not None:compose_full_actors(code=code,catalog_bytes=raw,state=state,actors=actors)
    room=json.loads(q.get('scumm-full-room-owned-json')) if 'room_context' in cat else None
    if room is not None:compose_room_owned(code=code,catalog_bytes=raw,state=state,actors=actors,room=room)
    raw_journal=json.loads(q.get('scumm-events3-json'));journal=compose_events3(bank=bank,journal=raw_journal,scene=state,**({'catalog_bytes':raw,'actors':actors,'room':room} if room is not None else {}))
    return state,bank,actors,room,resource,journal,raw_journal

def logical(state,actors,room,resource):return (deepcopy(state['vars']),None if actors is None else (deepcopy(actors['actors']),actors['room_known'],actors['current_room']),None if room is None else (deepcopy(room['state']),room['current_room'],room['room_owned_actor_room_generation']),deepcopy(resource['resources']))

def main():
    p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();assert not a.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]);binary=sha256_file(a.qemu);cases=[]
    names=('same0_direct','same2_direct','same0_var','same2_var','same2_var_zak','same255_direct','same255_var','already_redraw','different','different0','to_zero','different_missing_room','wide0','wide2','negative','missing_actor','unknown_room','missing_room','badvar')
    for version in (1,2):
     for name in names:
      baseline=None
      for mask in range(4):
       with tempfile.TemporaryDirectory(prefix='scumm-room-load-same-') as tmp:
        path,code,pc,target,cur=make(Path(tmp),version,name);raw=path.read_bytes()
        with QMP(a.qemu,version,code,30,full_catalog=path) as q:
         q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
         before,bank,a0,r0,res0,_,_=capture(q,path,code);graph=read_candidates(q,bank);node=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==pc)
         expect((node['opcode'],node['handler_id']),(code[pc],94),'source LOADROOM alias')
         # Potential metadata is not evidence that a transition occurred.
         expect((node['effect_domains'],node['effect_access'],node['subject_operand'],node['effect_details']),
          (['room','actor','resource','script','ui','audio','variable'],'write',0,[
           {'domain':'room','access':'write','condition':'load_room_redraw','target_operand':0},
           {'domain':'actor','access':'read','condition':'current_room'},
           {'domain':'resource','access':'read_write','condition':'room_transition','target_operand':0},
           {'domain':'script','access':'write','condition':'room_transition'},
           {'domain':'actor','access':'write','condition':'room_transition'},
           {'domain':'ui','access':'write','condition':'room_transition'},
           {'domain':'audio','access':'write','condition':'room_transition'},
           {'domain':'variable','access':'write','condition':'room_transition'}]),'provisional source effects')
         q.run();state,bank,actors,room,res,journal,raw_journal=capture(q,path,code)
         fault=name=='badvar';different=name in ('different','different0','to_zero','different_missing_room','wide0','wide2','negative');missing=name in ('missing_actor','unknown_room','missing_room');negative=fault or different or missing;prefix=pc//4
         expect((state['status'],state['fault'],state['pc'],state['retired']),((5,5,pc,prefix) if fault else (6,0,pc,prefix) if negative else (3,0,len(code),prefix+2)),'terminal')
         if different:expect(state['blocked_reason'],'room_transition_required','different-room dependency')
         if negative and not fault:expect((state.get('room_load_target_known'),state.get('room_load_target')),(True,target),'resolved signed target diagnostic')
         if fault or not negative:expect(('room_load_target_known' in state or 'room_load_target' in state),False,'no stale diagnostic after badvar or STOP')
         if name in ('missing_actor','unknown_room'):expect(state['blocked_reason'],'room_load_actor_context_required','provisional missing actor room')
         if name=='missing_room':expect(state['blocked_reason'],'room_load_context_required','provisional missing room-owned authority')
         expect(res['resources'],res0['resources'],'resource state unchanged')
         if actors is not None:expect((actors['actors'],actors['room_known'],actors['current_room']),(a0['actors'],a0['room_known'],a0['current_room']),'actor table and room binding unchanged')
         if room is not None:
          expect((room['current_room'],room['room_owned_actor_room_generation']),(r0['current_room'],r0['room_owned_actor_room_generation']),'borrowed current room and generation unchanged')
          expected=deepcopy(r0['state']);expected['full_redraw']=expected['full_redraw'] if negative else 1;expect(room['state'],expected,'room redraw only')
          scene=compose_room_scene(code=code,catalog_bytes=raw,state=state,actors=actors,room=room,bank=bank,graph=graph,journal=raw_journal)
          expect(scene['room']['state'],expected,'current logical room scene')
          stale=deepcopy(room);stale['state']['room_palette'][255]^=1
          try:compose_room_owned(code=code,catalog_bytes=raw,state=state,actors=actors,room=stale)
          except SceneInputError:pass
          else:raise AssertionError('tampered room snapshot accepted')
         else:scene=None
         rows=journal['witnesses'];disasm=[r for r in rows if r['channel']==0];expect(len(disasm),state['retired'] if mask&1 else 0,'retirement capture')
         changes=[r['change'] for r in rows if r['channel']==1 and r['pc']==pc];want=[]
         if mask&2 and not negative and not r0['state']['full_redraw']:want=[(5,0,0,1)]
         expect([(v['field'],v['subject'],v['before'],v['after']) for v in changes if v['domain']=='room'],want,'redraw event only')
         expect([v for v in changes if v['domain'] in ('resource','actor','script','ui','audio','variable','control')],[],'no transition effects')
         for v in changes:expect((v['domain'],v['value_kind'],v['source_id'],v['source_sha256']),('room',0,0,sha256(raw).hexdigest()),'catalog-bound source event')
         if mask&1 and not negative:
          witness=next(r for r in disasm if r['pc']==pc);expect((witness['opcode'],witness['resolved_signed'][0]),(code[pc],target),'full-width resolved target')
         expect((journal['observation']['dropped'],journal['observation']['exhausted']),([0,0],False),'no observer loss')
         current=logical(state,actors,room,res);baseline=deepcopy(current) if baseline is None else baseline;expect(current,baseline,'mask invariant state')
         for reset in ('software','system'):
          q.set('scumm-restart',True) if reset=='software' else q.reset();st,_,act,rr,rs,_,_=capture(q,path,code);expect(('room_load_target_known' in st or 'room_load_target' in st),False,reset+' clears target diagnostic');expect(logical(st,act,rr,rs),logical(before,a0,r0,res0),reset+' restored');q.run();st,_,act,rr,rs,_,_=capture(q,path,code);expect((st['status'],st['fault'],st['pc'],st['retired']),(state['status'],state['fault'],state['pc'],state['retired']),reset+' terminal');expect(logical(st,act,rr,rs),current,reset+' replay')
         cases.append(dict(version=version,dialect='classic',case=name,mask=mask,opcode=code[pc],code_hex=code.hex(),code_sha256=sha256(code).hexdigest(),catalog_sha256=sha256(raw).hexdigest(),outcome='fault' if fault else 'dependency' if negative else 'executed',status=state['status'],fault=state['fault'],pc=state['pc'],retired=state['retired'],current_room=cur,resolved_target=target,game='zak' if name=='same2_var_zak' else 'maniac',graph=graph,scene=scene,witnesses=deepcopy(rows),passed=True))
    expect(sha256_file(a.qemu),binary,'binary unchanged')
    with a.output.open('x') as f:json.dump(dict(schema='fdisbull-room-load-same-native-1',binary_sha256=binary,cases=cases,qualification='authored SMALL_HEADER same-room logical state only; no pixels or general transition'),f,indent=2);f.write('\n')
if __name__=='__main__':main()
