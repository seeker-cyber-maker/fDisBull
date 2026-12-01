#!/usr/bin/env python3
"""Independent CPU-parsed walk-intent scenes from authored v1/v2 room bytes.

This checks destination selection and scheduling intent, not motion ticks.
The guest owner runs it against one immutable candidate.
SPDX-License-Identifier: GPL-2.0-or-later
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile

from actor_snapshot_v2_composition import compose_full_actors_v2
from actor_geometry_composition import compose_actor_geometry,SceneInputError
from events3_composition import load_full_view,compose_events3
from resource_context_composition import bind_resource_context
from scene_composition import read_candidates
from test_full_actor_native import context_rows
from test_native import QMP,expect


def room_bytes(*,empty=False,flags=0):
    raw=bytearray(29 if empty else 39);raw[:2]=len(raw).to_bytes(2,'little')
    raw[21]=28;raw[28]=0 if empty else 1
    if not empty:raw[29:37]=bytes((10,20,10,20,10,20,0,flags))
    # One box's two-byte route matrix is all zero: row offset0, next box0.
    return bytes(raw)


def catalog(base,version,code,raw,*,same=False,game='other',ego=1):
    ctx=context_rows();ctx.update(current_room=4,snapshot_version=2,ego_var=0,
        geometry=dict(room_id=4,resource_id=4,room_generation=2),game=game,ego_actor=ego)
    ctx['actors'][1].update(room=4,x=15 if same else 0,y=15 if same else 0)
    (base/'room.bin').write_bytes(raw)
    tables={name:dict(count=5 if name=='room' else 0,bounds_known=True,
        entries_complete=False,rows=[]) for name in ('costume','room','script','sound')}
    tables['room']['rows']=[dict(id=4,backing='available',size=len(raw),path='room.bin',
        sha256=sha256(raw).hexdigest(),initial_resident=True,initial_locked=False)]
    data=dict(schema='fdisbull-scumm-full-catalog-1',version=version,dialect='classic',
        code_sha256=sha256(code).hexdigest(),code_size=len(code),variable_count=128,
        cutscene_exit_key=-1,game_hooks='none',resources=[],actor_context=ctx,
        resource_context=dict(schema='fdisbull-scumm-full-resources-1',game='maniac' if game=='maniac' else 'other',
                              tables=tables,script_aliases=[]))
    path=base/'catalog.json';path.write_text(json.dumps(data,sort_keys=True)+'\n')
    return path


def capture(q,code,path):
    encoded=path.read_bytes();state=json.loads(q.get('scumm-full-state-json'))
    bank,snapshot=bind_resource_context(catalog_bytes=encoded,state=state,
        wrapper=json.loads(q.get('scumm-full-resource-context-json')),
        bank=load_full_view(code,encoded,state))
    actors=compose_full_actors_v2(code=code,catalog_bytes=encoded,state=state,
        actors=json.loads(q.get('scumm-full-actors-json')))
    geometry=compose_actor_geometry(catalog_bytes=encoded,state=state,bank=bank,actor_snapshot=actors,
        geometry=json.loads(q.get('scumm-full-actor-geometry-json')))
    journal=compose_events3(bank=bank,journal=json.loads(q.get('scumm-events3-json')),scene=state)
    return state,bank,dict(actors=actors['actors'],actor_packet=actors,geometry=geometry,
                           resources=snapshot['resources'],journal=journal)


def logical(packet):
    return {key:deepcopy(packet[key]) for key in ('actors','resources','geometry')}


CASES=(
    ('adjust',bytes.fromhex('1e01050f00'),False,0,False,(10,15,0),2,5),
    ('wide65537',bytes.fromhex('1a28ff7f5a28ff7f5a2803005e01280f00'),False,0,False,(10,15,0),5,65537),
    ('negative',bytes.fromhex('1a28ffff5e01280f00'),False,0,False,(10,15,0),3,-1),
    ('empty',bytes.fromhex('1a28ceff1a292c017e01282900'),True,0,False,(-50,300,255),4,-50),
    ('same_position',bytes.fromhex('1e010f0f00'),False,0,True,None,2,15),
    ('invisible',bytes.fromhex('1e01050f00'),False,0x80,False,(5,15,255),2,5),
    ('nonplayer_box',bytes.fromhex('1e01050f00'),False,0xa0,False,(10,15,0),2,5),
    ('player_box',bytes.fromhex('1a2a01001a2b01001e01050f00'),False,0xa0,False,(5,15,255),4,5),
)


def run_case(binary,version,mask,case,game='other',ego=1):
    name,code,empty,flags,same,dest,retired,original_x=case
    raw=room_bytes(empty=empty,flags=flags)
    with tempfile.TemporaryDirectory(prefix='scumm-geometry-native-') as tmp:
        base=Path(tmp);path=catalog(base,version,code,raw,same=same,game=game,ego=ego)
        with QMP(binary,version,code,10,full_catalog=path) as q:
            q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
            _,bank,before=capture(q,code,path);graph=read_candidates(q,bank)
            expect(q.state()['retired'],0,'geometry source parsing does not execute')
            expect(any(n['instruction']['handler']=='o2_walkActorTo' for n in graph['nodes']),True,
                   'CPU graph exposes walk candidate')
            (base/'room.bin').write_bytes(b'changed after admission')
            q.run();state,bank,final=capture(q,code,path)
            expect((state['pc'],state['status'],state['retired']),(len(code),3,retired),'walk script completes')
            a=final['actors'][1]
            if dest is None:expect(a,before['actors'][1],'same-position walk leaves all actor fields')
            else:
                expect((a['walk_dest_x'],a['walk_dest_y'],a['walk_dest_box']),dest,'source-selected destination')
                expect((a['walk_dest_dir'],a['walk_point3_x'],a['walk_current_box'],a['moving']),
                       (-1,32000,0,7),'walk intent preserves turn and starts both leg flags')
                expect((a['x'],a['y'],a['need_redraw']),(0,0,False),'walk intent precedes motion ticks')
            rows=final['journal']['witnesses'];disasm=[r for r in rows if r['channel']==0]
            expect(len(disasm),retired if mask&1 else 0,'DISASM mask/retirement')
            if mask&1:
                walk=next(r for r in disasm if r['pc']==len(code)-5)
                expect(walk['next_pc'],len(code)-1,'walk successor before authored STOP')
                expect(walk['resolved_signed'][1],original_x,'full-width coordinate witness')
            if mask&2 and dest is not None:
                effects=[r for r in rows if r['channel']==1 and r['change']['domain']=='actor']
                expect(any(r['change']['field']==19 and r['change']['after']==dest[0] for r in effects),True,
                       'SCENE records adjusted walk destination')
            native=json.loads(q.get('scumm-full-actor-geometry-json'))
            for bad_kind in ('digest','flag','generation','checkpoint','bool_count','actor_checkpoint'):
                bad=deepcopy(native);actor=deepcopy(final['actor_packet'])
                if bad_kind=='digest':bad['actor_geometry_sha256']='0'*64
                elif bad_kind=='flag':
                    if bad['flags']:bad['flags'][0]^=1
                    else:bad['flags']=[0]
                elif bad_kind=='generation':bad['resource_generation']+=1
                elif bad_kind=='checkpoint':bad['retired']+=1
                elif bad_kind=='bool_count':bad['box_count']=True
                else:actor['checkpoint']['retired']+=1
                try:compose_actor_geometry(catalog_bytes=path.read_bytes(),state=state,bank=bank,
                                            actor_snapshot=actor,geometry=bad)
                except SceneInputError:pass
                else:raise AssertionError('altered geometry admitted: '+bad_kind)
            for reset in ('software','system'):
                if reset=='software':q.set('scumm-restart',True)
                else:q.reset()
                _,_,restored=capture(q,code,path)
                expect(logical(restored),logical(before),reset+' restores geometry-linked actor state')
            return dict(case=name,version=version,game=game,ego=ego,mask=mask,passed=True,code_sha256=sha256(code).hexdigest(),
                        room_sha256=sha256(raw).hexdigest(),logical=logical(final))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    args=p.parse_args()
    if args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
        p.error('receipt must remain outside the source tree')
    digest=sha256(args.qemu.read_bytes()).hexdigest();results=[]
    planned=[(version,case,'other',1) for version in (1,2) for case in CASES]
    for ego,name,dest in ((1,'mm_ego_player',(5,15,255)),(2,'mm_other_ego',(10,15,0))):
        planned.append((1,(name,bytes.fromhex('1e01050f00'),False,0xa0,False,dest,2,5),'maniac',ego))
    for version,case,game,ego in planned:
        baseline=None
        for mask in range(4):
            result=run_case(args.qemu,version,mask,case,game,ego)
            if baseline is None:baseline=result['logical']
            else:expect(result['logical'],baseline,'geometry mask invariance')
            results.append(result)
    expect(sha256(args.qemu.read_bytes()).hexdigest(),digest,'binary unchanged')
    with args.output.open('x') as stream:
        json.dump(dict(schema='fdisbull-scumm-geometry-native-1',binary_sha256=digest,
                       qualification=dict(authored=True,motion_ticks=False,rendered=False),cases=results),stream,indent=2)
        stream.write('\n')
    print('Geometry walk-intent scene experiment passed: 72 version/case/mask contexts')


if __name__=='__main__':main()
