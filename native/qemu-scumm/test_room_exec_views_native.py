#!/usr/bin/env python3
"""Authored full-profile room-view mapping and static decode; guest owner runs.

No child instruction is executed and no LOADROOM transition is claimed.
The room status enum is not exposed by QOM: absent, malformed and unavailable
inputs are tested only for their externally observable lack of registered view.
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import tempfile

HERE = Path(__file__).resolve().parent
DEFAULT = HERE
sys.path.insert(0, os.environ.get('FDISBULL_SCUMM_HOST', str(DEFAULT)))
from test_native import QMP, expect, sha256_file
from test_full_actor_native import context_rows
from test_full_scheduler_native import start_pass
from test_room_color_native import initial_room
from room_owned_rmo2 import compose_room_owned_rmo2
from events3_composition import load_full_scheduler_views

ROOT = bytes.fromhex('1a28010000')
PROFILE = 'classic_amiga_v2_small_header_non_he_maniac'

def authored_room(case):
    raw=bytearray(40);raw[:2]=(40).to_bytes(2,'little')
    raw[24:26]=(28 if case in ('both','exit_only') else 0).to_bytes(2,'little')
    raw[26:28]=(32 if case in ('both','entry_only') else 0).to_bytes(2,'little')
    raw[28:32]=bytes.fromhex('00112233');raw[32:37]=bytes.fromhex('1a29010000')
    if case=='malformed':raw[26:28]=(2).to_bytes(2,'little')
    return bytes(raw)

def make_catalog(base,case):
    actor=context_rows();actor.update(game='maniac',current_room=0)
    room=initial_room();room.update(profile=PROFILE,do_effect=1)
    data=authored_room(case);tables={k:dict(count={'room':3,'script':2}.get(k,0),bounds_known=True,entries_complete=False,rows=[]) for k in ('costume','room','script','sound')}
    if case=='unavailable':
        tables['room']['rows']=[dict(id=2,backing='unavailable',size=len(data),sha256=sha256(data).hexdigest(),initial_resident=False,initial_locked=False)]
    else:
        (base/'room.bin').write_bytes(data)
        tables['room']['rows']=[dict(id=2,backing='available',size=len(data),path='room.bin',sha256=sha256(data).hexdigest(),initial_resident=True,initial_locked=False)]
    catalog=dict(schema='fdisbull-scumm-full-catalog-1',version=2,dialect='classic',code_size=len(ROOT),code_sha256=sha256(ROOT).hexdigest(),variable_count=128,cutscene_exit_key=-1,game_hooks='none',scheduler='v2-global-pass',root_script_id=1,resources=[],actor_context=actor,room_context=room,resource_context=dict(schema='fdisbull-scumm-full-resources-1',game='maniac',tables=tables,script_aliases=[]))
    path=base/'catalog.json';path.write_text(json.dumps(catalog,sort_keys=True)+'\n');return path,data

def expected_views(case):
    if case=='both':return [(2,28,10001),(3,32,10002)]
    if case=='exit_only':return [(2,28,10001)]
    if case=='entry_only':return [(2,32,10002)]
    return []

def decode_views(q,case,room):
    actual=[]
    for view_id,offset,entry_id in expected_views(case):
        q.set('scumm-full-source-view',view_id);q.set('scumm-source-pc',0)
        packet=json.loads(q.get('scumm-full-source-decode-json'));source=packet['source'];body=room[offset:]
        expect((packet['schema'],packet['version'],packet['dialect']),('fdisbull-scumm-source-decode-2',2,'classic'),'full source schema')
        expect((source['kind'],source['id'],source['resource_kind'],source['resource_id'],source['resource_sha256'],source['body_offset'],source['body_size'],source['code_sha256'],source['entry_pc'],source['entry_id']),('view',view_id,1,2,sha256(room).hexdigest(),offset,len(body),sha256(body).hexdigest(),0,entry_id),'room source identity')
        expect((packet['records'][0]['pc'],packet['records'][0]['opcode']),(0,body[0]),'CPU decodes mapped first instruction')
        actual.append(packet)
    error=q.set('scumm-full-source-view',len(expected_views(case))+2,error=True)
    if 'SCUMM_SOURCE: view unavailable' not in error.get('desc',''):raise AssertionError(error)
    q.set('scumm-full-source-view',0)
    return actual

def room_checkpoint(q,raw):
    state=json.loads(q.get('scumm-full-state-json'))
    actors=json.loads(q.get('scumm-full-actors-json'))
    room=json.loads(q.get('scumm-full-room-owned-json'))
    resources=json.loads(q.get('scumm-full-resources-json'))
    bank=load_full_scheduler_views(root_code=ROOT,catalog_bytes=raw,state=state,resources=resources,root_view_id=1,script_bytes={})
    composed=compose_room_owned_rmo2(code=ROOT,catalog_bytes=raw,state=state,actors=actors,room=room,bank=bank)
    expect((room['schema'],room['current_room'],room['state']['do_effect']),
           ('fdisbull-scumm-full-room-owned-2',0,1),'bound authored RMO2 room')
    expect(composed['state'],room['state'],'composed room state')
    return dict(state=state,actors=actors,room=room,resources=resources,composed=composed)

def mapping_cases(binary):
    rows=[]
    for case in ('both','exit_only','entry_only','absent','malformed','unavailable'):
      baseline=None
      for mask in range(4):
       with tempfile.TemporaryDirectory(prefix='room-views-') as tmp:
        path,room=make_catalog(Path(tmp),case);raw=path.read_bytes()
        with QMP(binary,2,ROOT,30,full_catalog=path) as q:
         q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
         before=room_checkpoint(q,raw);expect(before['state']['retired'],0,'no mapping retirement')
         views=decode_views(q,case,room);normalized=[p['source'] for p in views]
         if baseline is None:baseline=deepcopy(normalized)
         else:expect(normalized,baseline,'view identities independent of observation mask')
         resets=[]
         for kind in ('software','system'):
          start_pass(q);dirty=room_checkpoint(q,raw);expect(dirty['state']['vars'][40],1,'real dirty parent instruction')
          q.set('scumm-restart',True) if kind=='software' else q.reset()
          reset=room_checkpoint(q,raw);state=reset['state'];expect((state['retired'],state['vars'][40]),(0,0),kind+' reset')
          expect(reset['room']['state'],before['room']['state'],kind+' restored logical RMO2 model')
          expect(reset['room']['room_owned_epoch']>dirty['room']['room_owned_epoch'],True,kind+' room epoch advances')
          expect(reset['room']['room_owned_generation']>dirty['room']['room_owned_generation'],True,kind+' room generation advances')
          again=decode_views(q,case,room);expect([p['source'] for p in again],normalized,kind+' immutable view identity')
          resets.append(dict(kind=kind,dirty=dirty,reset=reset,decoded=again))
         rows.append(dict(case=case,mask=mask,version=2,dialect='classic',catalog_sha256=sha256(raw).hexdigest(),room_sha256=sha256(room).hexdigest(),root_hex=ROOT.hex(),root_sha256=sha256(ROOT).hexdigest(),initial=before,decoded=views,resets=resets,outcome='static_view_tested'))
    return rows

def graph_cases(binary):
    rows=[]
    for version in (1,2):
      for opcode in (0x72,0xf2):
       code=bytes((opcode,2 if opcode==0x72 else 40,0))
       with tempfile.TemporaryDirectory(prefix='loadroom-graph-') as tmp:
        cat=dict(schema='fdisbull-scumm-full-catalog-1',version=version,dialect='classic',code_size=len(code),code_sha256=sha256(code).hexdigest(),variable_count=128,cutscene_exit_key=-1,game_hooks='none',resources=[])
        path=Path(tmp)/'catalog.json';path.write_text(json.dumps(cat,sort_keys=True)+'\n')
        with QMP(binary,version,code,30,full_catalog=path) as q:
         q.set('scumm-source-pc',0);packet=json.loads(q.get('scumm-full-source-decode-json'));insn=packet['records'][0];edges=insn['successors']
         expect((insn['opcode'],insn['handler_id']),(opcode,94),'canonical LOADROOM handler')
         expect([e['kind'] for e in edges],['room_transition','assumed_return_if_context_survives'],'static possible successors')
         expect((edges[0]['target_kind'],edges[0]['target_id'],edges[0]['operand']),( 'room_entry',2 if opcode==0x72 else None,insn['args'][0]),'raw transition operand')
         expect((edges[1]['pc'],edges[1]['in_range']),(2,True),'possible surviving caller')
         state=json.loads(q.get('scumm-full-state-json'));expect(state['retired'],0,'static graph has no retirement')
         rows.append(dict(version=version,opcode=opcode,code_hex=code.hex(),code_sha256=sha256(code).hexdigest(),catalog_sha256=sha256(path.read_bytes()).hexdigest(),state=state,decoded=packet,outcome='static_graph_tested'))
    return rows

def main():
    p=argparse.ArgumentParser();p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();binary=sha256_file(a.qemu)
    mapping=mapping_cases(a.qemu);graph=graph_cases(a.qemu);expect(sha256_file(a.qemu),binary,'same binary throughout')
    with a.output.open('x') as f:json.dump(dict(schema='fdisbull-room-exec-view-native-1',binary_sha256=binary,mapping_cases=mapping,graph_cases=graph,qualification='authored source mapping and CPU static parsing; no child execution or transition claim'),f,indent=2);f.write('\n')

if __name__=='__main__':main()
