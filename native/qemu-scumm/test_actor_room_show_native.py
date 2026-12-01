#!/usr/bin/env python3
"""Independent room-aware visible assignment with three raw-asset animations.
SPDX-License-Identifier: GPL-2.0-or-later
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile

from actor_geometry_composition import compose_actor_geometry
from actor_show_scale_composition import compose_actor_show_scale,SceneInputError
from actor_snapshot_v2_composition import compose_full_actors_v2
from scene_composition import read_candidates
from test_actor_costume_native import make_catalog
from test_actor_geometry_native import room_bytes
from test_actor_visible_native import capture_visible,logical as visible_logical
from test_native import QMP,expect


def three_frames(version,malformed=False):
    raw=bytearray(128);raw[:2]=(128).to_bytes(2,'little');raw[4]=11;raw[5]=0x58
    raw[7:9]=(108).to_bytes(2,'little');raw[110:113]=b'\x11\x11\x11'
    mask=b'\x80' if version==1 else b'\x00\x80'
    for animation,offset,command in ((0,70,2),(4,80,3),(8,90,4)):
        raw[41+2*animation:43+2*animation]=(128 if malformed and animation==8 else offset).to_bytes(2,'little')
        raw[offset:offset+len(mask)+2]=mask+bytes((command,0))
    return bytes(raw)


def make_room_catalog(base,version,name):
    code=bytes.fromhex('1301000400' if name=='zero_costume' else '1301020400')
    raw=three_frames(version,name=='malformed_third');path=make_catalog(base,version,code,raw)
    cat=json.loads(path.read_bytes());ctx=cat['actor_context']
    ctx['current_room']=4;ctx['actors'][1].update(room=3 if name=='offroom' else 4,
        visible=True,need_redraw=True,moving=0,costume=1,x=5,y=15,
        facing=270,target_facing=90,walkbox=255,walk_dest_box=255,walk_dest_x=22)
    ctx['palette']=[9]*768;ctx['costume_presentation']=[dict(id=i,need_bg_reset=False) for i in range(3)]
    ctx['show_scale']=[dict(id=i,scale_x=1,scale_y=2) for i in range(3)]
    ctx['geometry']=dict(room_id=4,resource_id=4,room_generation=2)
    ctx['costume_state'][1].update(sound_counter=5,sound_pos=6,anim_type=[1]*16,
        current=[2]*16,start=[3]*16,end=[4]*16,frame=[5]*16)
    ctx['animation_frames']=[dict(id=i,init_frame=1,walk_frame=0,stand_frame=0,
        talk_start_frame=0,talk_stop_frame=2) for i in range(3)]
    if name=='assert_62':ctx['animation_frames'][1]['init_frame']=62
    row=cat['resource_context']['tables']['costume']['rows'][0];row['id']=2
    cat['resource_context']['tables']['costume']['count']=3
    if name=='missing_new':
        row['backing']='unavailable';del row['path']
    room=room_bytes(flags=1);(base/'room.bin').write_bytes(room)
    cat['resource_context']['tables']['room'].update(count=5,rows=[dict(id=4,backing='available',
        size=len(room),sha256=sha256(room).hexdigest(),path='room.bin',initial_resident=True,initial_locked=False)])
    path.write_text(json.dumps(cat,sort_keys=True)+'\n')
    return path,code,raw


def capture_room(q,code,path):
    state,bank,packet=capture_visible(q,code,path)
    packet['scale']=compose_actor_show_scale(catalog_bytes=path.read_bytes(),state=state,bank=bank,
        show_scale=json.loads(q.get('scumm-full-actor-show-scale-json')))
    actors=compose_full_actors_v2(code=code,catalog_bytes=path.read_bytes(),state=state,
        actors=json.loads(q.get('scumm-full-actors-json')))
    packet['geometry']=compose_actor_geometry(catalog_bytes=path.read_bytes(),state=state,bank=bank,
        actor_snapshot=actors,geometry=json.loads(q.get('scumm-full-actor-geometry-json')))
    return state,bank,packet


def logical(packet):
    result=visible_logical(packet);result['scale']=deepcopy(packet['scale']['actors'])
    result['geometry']=deepcopy(packet['geometry']);return result


def run_case(binary,version,mask,name):
    with tempfile.TemporaryDirectory(prefix='scumm-room-show-native-') as tmp:
        path,code,raw=make_room_catalog(Path(tmp),version,name)
        with QMP(binary,version,code,10,full_catalog=path) as q:
            q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
            _,bank,before=capture_room(q,code,path);graph=read_candidates(q,bank)
            expect(q.state()['retired'],0,'room-show parsing does not execute')
            candidate=next(c for c in graph['scene_candidates'] if c['anchor']['pc']==0)
            expect(next(d for d in candidate['effect_details'] if d['condition']=='visible_costume_load')['target_operand'],1,'parsed new-costume operand')
            q.run();state,bank,after=capture_room(q,code,path)
            expect(after['journal']['observation']['exhausted'],False,'valid observer payload accepted')
            expect(after['journal']['observation']['dropped'],[0,0],'compound observation fits declared capacity')
            negative=name in ('malformed_third','assert_62','missing_new')
            if negative:
                expect((state['pc'],state['retired']),(0,0),'failed compound operation is unretired')
                expect((state['status'],state['fault']),
                       (6,0) if name=='missing_new' else (5,1 if name=='assert_62' else 8),
                       'distinct dependency versus source fault')
                expect(logical(after),logical(before),'failed late stage preserves all state and residency')
            else:
                expect((state['status'],state['pc'],state['retired']),(3,5,2),'room-aware assignment completion')
                a=after['actors'][1];c=after['costume'][1];sc=after['scale']['actors'][1]
                expect((a['x'],a['y'],a['walkbox'],a['walk_dest_box'],a['walk_dest_x']),
                       (10,15,0,0,-1),'room-byte geometry adjustment')
                expect((sc['scale_x'],sc['scale_y']),(255,255),'early scale override')
                expect((a['visible'],a['need_redraw'],a['moving'],a['target_facing']),
                       (True,True,0,270),'show stops geometry turn and restores visibility')
                expect(after['presentation']['actors'][1]['need_bg_reset'],True,'hide background-reset intent')
                expect(c['needs_init'],True,'early show does not clear costume-needs-init')
                expect((c['anim_counter'],c['sound_counter'],c['sound_pos'],c['stopped']),(0,0,0,0),'reset counters')
                animated=name=='three_frames'
                expect((c['anim_progress'],c['frame_byte']),(0,2) if animated else (7,5),'source frame/progress gate')
                expect(c['frame'],[8]+[65535]*15 if animated else [65535]*16,'three sequential channel decodes')
                if animated:
                    expect((c['current'][0],c['start'][0],c['end'][0]),(4,4,4),'final third frame')
                expect(after['palette'][256:272],list(range(16)) if version==2 else [9]*16,'palette after full show')
                row=next(r for r in after['resources'] if r['scumm_type']==0)
                expect((row['resident'],row['locked']),(0 if name=='zero_costume' else 1,1),'new resource load and retained lock')
                if mask&2:
                    effects=[r['change'] for r in after['journal']['witnesses'] if r['channel']==1 and r['pc']==0]
                    key=lambda r:(r['domain'],r['field'])
                    for effect in effects:
                        if effect['domain']=='actor':
                            subject=effect['subject']>>8 if effect['field']==25 or 33<=effect['field']<=37 else effect['subject']
                            expect(subject,1,'every compound actor effect targets the decoded actor')
                    loads=[r for r in effects if key(r)==('resource',5)]
                    expect([(r['subject'],r['before'],r['after']) for r in loads],
                           [] if name=='zero_costume' else [(2,0,1)],'implicit load emitted exactly once')
                    expect([r['field'] for r in effects[:8]],[26,7,28,29,15,38,27,30],'hide/reset begins in source order')
                    scaled=[r['field'] for r in effects if r['domain']=='actor' and r['field'] in (39,40)]
                    expect(scaled,[40,39],'scale Y assignment precedes X')
                    moving=[(r['before'],r['after']) for r in effects if key(r)==('actor',6)]
                    expect(moving,[(0,4),(4,0)],'adjustment turn then final stop retain intermediate state')
                    shown=max(i for i,r in enumerate(effects) if key(r)==('actor',7) and r['after']==1)
                    if version==2:
                        expect(min(i for i,r in enumerate(effects) if key(r)==('actor',25))>shown,True,'palette reset follows completed show')
                    channels=[r for r in effects if key(r)==('actor',34) and r['source_sha256']==sha256(raw).hexdigest()]
                    expect([r['after'] for r in channels],[2,3,4] if animated else [],'asset-sourced sequential channel values')
                    framebytes=[r['after'] for r in effects if key(r)==('actor',32)]
                    expect(framebytes,[0,1,2] if animated else [],'three actual frame-byte assignments')
            expect(len([r for r in after['journal']['witnesses'] if r['channel']==0]),
                   (0 if negative else 2) if mask&1 else 0,'compound DISASM exact-once retirement')
            snapshot=json.loads(q.get('scumm-full-actor-show-scale-json'));snapshot['actors'][1]['scale_x']^=1
            try:compose_actor_show_scale(catalog_bytes=path.read_bytes(),state=state,bank=bank,show_scale=snapshot)
            except SceneInputError:pass
            else:raise AssertionError('altered show scale admitted')
            for reset in ('software','system'):
                if reset=='software':q.set('scumm-restart',True)
                else:q.reset()
                _,_,restored=capture_room(q,code,path)
                expect(logical(restored),logical(before),reset+' restores complete compound state')
            return dict(case=name,version=version,mask=mask,passed=True,executed=not negative,
                        code_sha256=sha256(code).hexdigest(),costume_sha256=sha256(raw).hexdigest(),logical=logical(after))


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--qemu',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True);args=p.parse_args()
    if args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]):p.error('receipt must remain outside source')
    digest=sha256(args.qemu.read_bytes()).hexdigest();results=[]
    for version in (1,2):
        for name in ('three_frames','zero_costume','offroom','malformed_third','assert_62','missing_new'):
            baseline=None
            for mask in range(4):
                result=run_case(args.qemu,version,mask,name)
                if baseline is None:baseline=result['logical']
                else:expect(result['logical'],baseline,'room-show mask invariance')
                results.append(result)
    expect(sha256(args.qemu.read_bytes()).hexdigest(),digest,'binary unchanged')
    with args.output.open('x') as stream:
        json.dump(dict(schema='fdisbull-scumm-room-show-native-1',binary_sha256=digest,cases=results,
                       qualification='24 authored execution and24 failure/dependency contexts; no rendering'),stream,indent=2)
        stream.write('\n')
    print('Room-aware visible native checks passed:24 execution +24 failure/dependency contexts')


if __name__=='__main__':main()
