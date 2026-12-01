#!/usr/bin/env python3
"""Independent authored old-bundle asset experiment, run by the guest owner.

Expected channel results are specified from pinned costume.cpp and actor.cpp.
The CPU parses and executes scripts; this driver only composes its snapshots.
SPDX-License-Identifier: GPL-2.0-or-later
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile

from actor_costume_composition import compose_actor_costume
from actor_palette_composition import compose_actor_palette
from actor_snapshot_v2_composition import compose_full_actors_v2
from events3_composition import load_full_view, compose_events3
from full_actor_composition import SceneInputError
from resource_context_composition import bind_resource_context
from scene_composition import read_candidates
from test_full_actor_native import context_rows
from test_native import QMP, expect, CheckFailure


def costume_row(index):
    return dict(id=index, needs_init=False, anim_type=[0]*16, anim_counter=17,
                sound_counter=0, sound_pos=0, stopped=2,
                current=[65535]*16, start=[65535]*16, end=[65535]*16,
                frame=[65535]*16, anim_progress=7, frame_byte=5)


def asset(version, malformed=False):
    raw=bytearray(128);raw[:2]=(128).to_bytes(2,'little')
    raw[4]=7;raw[5]=0x58;raw[7:9]=(60).to_bytes(2,'little')
    raw[41:43]=(70).to_bytes(2,'little')
    raw[43:45]=(128 if malformed else 80).to_bytes(2,'little')
    raw[62:65]=bytes((0x11,0x79,0x7a))
    mask=b'\xc0' if version==1 else b'\x00\xc0'
    raw[70:70+len(mask)+3]=mask+bytes((2,0x82,255))
    raw[80:80+len(mask)+4]=mask+bytes((3,1,4,0))
    return bytes(raw)


def make_catalog(base, version, code, raw):
    ctx=context_rows();ctx['actors'][1].update(room=2,costume=1,facing=270)
    ctx.update(snapshot_version=2,old_bundle_no_new_costumes=True,
               palette=[0]*768,costume_state=[costume_row(i) for i in range(3)],
               animation=[dict(id=i,stand_frame=0,walk_script=0) for i in range(3)])
    (base/'costume.bin').write_bytes(raw)
    tables={name:dict(count=2 if name=='costume' else 0,bounds_known=True,
                     entries_complete=False,rows=[]) for name in ('costume','room','script','sound')}
    tables['costume']['rows']=[dict(id=1,backing='available',size=len(raw),
        sha256=sha256(raw).hexdigest(),path='costume.bin',initial_resident=False,initial_locked=True)]
    cat=dict(schema='fdisbull-scumm-full-catalog-1',version=version,dialect='classic',
             code_sha256=sha256(code).hexdigest(),code_size=len(code),variable_count=128,
             cutscene_exit_key=-1,game_hooks='none',resources=[],actor_context=ctx,
             resource_context=dict(schema='fdisbull-scumm-full-resources-1',game='other',
                                   tables=tables,script_aliases=[]))
    path=base/'catalog.json';path.write_text(json.dumps(cat,sort_keys=True)+'\n')
    return path


def capture(q, code, path):
    encoded=path.read_bytes();state=json.loads(q.get('scumm-full-state-json'))
    bank=load_full_view(code,encoded,state)
    bank,resources=bind_resource_context(catalog_bytes=encoded,state=state,bank=bank,
        wrapper=json.loads(q.get('scumm-full-resource-context-json')))
    actors=compose_full_actors_v2(code=code,catalog_bytes=encoded,state=state,
        actors=json.loads(q.get('scumm-full-actors-json')))
    costume=compose_actor_costume(catalog_bytes=encoded,state=state,bank=bank,
        costumes=json.loads(q.get('scumm-full-actor-costume-state-json')))
    palette=compose_actor_palette(catalog_bytes=encoded,state=state,
        palette=json.loads(q.get('scumm-full-actor-palette-json')))
    journal=compose_events3(bank=bank,journal=json.loads(q.get('scumm-events3-json')),scene=state)
    return state,bank,dict(actors=actors['actors'],costume=costume['actors'],
                           resources=resources['resources'],palette=palette['values'],journal=journal)


def active(packet):
    return {key:deepcopy(packet[key]) for key in ('actors','costume','resources','palette')}


def expect_frame_zero(packet, moving):
    a=packet['actors'][1];c=packet['costume'][1];r=packet['resources'][0]
    expect((a['facing'],a['moving'],a['need_redraw']),(270,moving,True),'ordinary frame actor')
    expect((c['anim_progress'],c['anim_counter'],c['frame_byte']),(0,0,0),'start progress/counter/frame')
    expect((c['current'][:2],c['start'][:2],c['end'][:2],c['frame'][:2]),
           ([0x8002,65535],[2,0],[4,65535],[0,0]),'decoded frame zero channels')
    expect((c['stopped'],r['resident'],r['locked']),(2,1,1),'load preserves lock')


def expect_start_order(packet,stop=False):
    rows=[r['change'] for r in packet['journal']['witnesses']
          if r['channel']==1 and r['phase']==0 and r['pc']==0]
    keys=[(r['domain'],r['field']) for r in rows]
    ordered=[('actor',31),('actor',15),('actor',27),('resource',5),('actor',34),('actor',32)]
    positions=[keys.index(key) for key in ordered]
    expect(positions,sorted(positions),'source start progress/redraw/counter/load/channels/frame order')
    if stop:expect(keys.index(('actor',6))>positions[-1],True,'movement stops after start frame')


def run_case(binary, version, mask, name):
    # animateActor's v1/v2 default frame is its full signed argument >> 2.
    prefix=bytes.fromhex('1a28ff7f')+bytes.fromhex('5a28ff7f')*7+bytes.fromhex('5a280800')
    cases={
        'start_and_direction':bytes.fromhex('1101001101f900'),
        'stop':bytes.fromhex('1101ff00'),
        'wide_frame':prefix+bytes.fromhex('51012800'),
        'malformed_direction':bytes.fromhex('1101001101f900'),
        'invisible_assign':bytes.fromhex('1301020400'),
        'invalid_costume_index':bytes.fromhex('11010000'),
    }
    code=cases[name];raw=asset(version,name=='malformed_direction')
    with tempfile.TemporaryDirectory(prefix='scumm-costume-native-') as tmp:
        base=Path(tmp);path=make_catalog(base,version,code,raw)
        if name=='invalid_costume_index':
            cat=json.loads(path.read_bytes());cat['actor_context']['actors'][1]['costume']=2
            path.write_text(json.dumps(cat,sort_keys=True)+'\n')
        with QMP(binary,version,code,10,full_catalog=path) as q:
            q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
            initial,bank,before=capture(q,code,path)
            graph=read_candidates(q,bank)
            expect(q.state()['retired'],0,'source parsing does not execute')
            expected_handler='o2_actorOps' if name=='invisible_assign' else 'o5_animateActor'
            expect(any(n['instruction']['handler']==expected_handler for n in graph['nodes']),
                   True,'CPU graph includes the authored costume operation')
            if name=='invisible_assign':
                instruction=next(n['instruction'] for n in graph['nodes'] if n['source']['pc']==0)
                details=[dict(domain='actor',access='write',condition='actor_valid'),
                         dict(domain='resource',access='read_write',condition='visible_costume_load',target_operand=1),
                         dict(domain='resource',access='read_write',condition='moving_old_costume',target_operand=None)]
                expect(instruction['effect_domains'],['actor','resource'],'conditional assignment domains')
                expect(instruction['effect_details'],details,'CPU identifies assigned costume operand')
                candidate=next(c for c in graph['scene_candidates'] if c['anchor']['pc']==0)
                expect(candidate['effect_details'],details,'scene candidate preserves conditional resource target')
            # The admitted immutable resource must survive a changed backing file.
            (base/'costume.bin').write_bytes(b'changed after admission')
            if name in ('start_and_direction','malformed_direction'):
                q.set('scumm-step-budget',1);q.run()
                middle,_,stage=capture(q,code,path)
                expect((middle['pc'],middle['retired']),(3,1),'ordinary frame retires once')
                expect_frame_zero(stage,4)
                if mask&2:expect_start_order(stage)
                q.set('scumm-step-budget',100)
            q.run();state,bank,final=capture(q,code,path)
            if name=='invalid_costume_index':
                expect((state['pc'],state['retired'],state['status'],state['fault']),
                       (0,0,5,8),'implicit load uses known invalid-index fault')
                expect(active(final),active(before),'invalid implicit load is atomic')
            elif name=='malformed_direction':
                expect((state['pc'],state['retired'],state['status'],state['fault']),
                       (3,1,5,8),'malformed direction remains unretired')
                expect(active(final),active(stage),'failed compound direction is atomic')
            else:
                expect((state['pc'],state['status']),(len(code),3),'asset script completes')
                c=final['costume'][1];a=final['actors'][1]
                if name=='invisible_assign':
                    expect((a['costume'],a['need_redraw']),(2,False),'invisible costume assignment')
                    expect((c['needs_init'],c['anim_counter'],c['stopped'],c['anim_progress'],c['frame_byte']),
                           (True,0,0,7,5),'assignment reset and retained frame/progress')
                    expect(all(c[key]==[65535]*16 for key in ('current','start','end','frame')),
                           True,'assignment resets every channel')
                    expect(final['palette'][256:272],list(range(16)) if version==2 else [0]*16,
                           'version-specific costume palette')
                elif name=='stop':
                    expect_frame_zero(final,0)
                    if mask&2:expect_start_order(final,stop=True)
                elif name=='start_and_direction':
                    expect((a['facing'],a['moving'],a['need_redraw']),(90,0,True),'immediate direction actor')
                    expect((c['stopped'],c['current'][:2],c['frame'][:2]),
                           (1,[0x8002,65535],[0,0]),'full-mask stop commands preserve channels')
                    if mask&2:
                        effects=[r['change'] for r in final['journal']['witnesses']
                                 if r['channel']==1 and r['phase']==0 and r['pc']==3]
                        expect([(r['domain'],r['field']) for r in effects],
                               [('actor',6),('actor',5),('actor',30),('actor',30)],
                               'source immediate turn precedes repeated full-mask decode')
                        expect([(r['before'],r['after']) for r in effects[-2:]],
                               [(2,3),(3,1)],'per-channel stop bits retain intermediate state')
                else:
                    expect(state['vars'][40],262144,'full-width animation argument')
                    expect((c['anim_progress'],c['anim_counter'],c['frame_byte']),(0,0,0),'wide no-animation progress')
                    expect(c['frame'],[65535]*16,'out-of-range frame has no channels')
                    expect(a['need_redraw'],True,'source redraw after no animation')
                expect(final['resources'][0]['resident'],0 if name=='invisible_assign' else 1,
                       'costume resource residency')
            rows=final['journal']['witnesses']
            disasm=[r for r in rows if r['channel']==0]
            expect(len(disasm),state['retired'] if mask&1 else 0,'DISASM mask and retirement')
            if mask&2:
                resource=[r for r in rows if r['channel']==1 and r['change']['domain']=='resource']
                expect(any(r['change']['field']==5 and r['change']['after']==1 for r in resource),
                       name not in ('invisible_assign','invalid_costume_index'),'SCENE includes required asset load')
                channels=[r for r in rows if r['channel']==1 and r['change']['domain']=='actor' and
                          26<=r['change']['field']<=37]
                expect(bool(channels),name!='invalid_costume_index','SCENE includes costume state')
                source_hash=sha256(path.read_bytes()).hexdigest() if name=='invisible_assign' else sha256(raw).hexdigest()
                expect(all(r['change']['source_sha256']==source_hash and
                           (r['change']['source_id']==0 if name=='invisible_assign' else
                            r['change']['source_id']>(1<<29)-1) for r in channels),
                       True,'channel changes bind the correct immutable source')
            stale=json.loads(q.get('scumm-full-actor-costume-state-json'));stale['retired']=state['retired']+1
            try:compose_actor_costume(catalog_bytes=path.read_bytes(),state=state,costumes=stale,bank=bank)
            except SceneInputError:pass
            else:raise AssertionError('mixed costume checkpoint accepted')
            for reset in ('software','system'):
                if reset=='software':q.set('scumm-restart',True)
                else:q.reset()
                _,_,restored=capture(q,code,path)
                expect(active(restored),active(before),reset+' restores actor, costume and residency')
            return dict(case=name,version=version,mask=mask,passed=True,
                        code_sha256=sha256(code).hexdigest(),asset_sha256=sha256(raw).hexdigest(),
                        graph_nodes=len(graph['nodes']),retired=state['retired'],
                        logical=active(final))


def reject_mixed_games(binary):
    cases=[]
    for actor_game,resource_game in (('maniac','other'),('other','maniac'),('zak','maniac')):
        with tempfile.TemporaryDirectory(prefix='scumm-mixed-game-') as tmp:
            path=make_catalog(Path(tmp),2,b'\x00',asset(2))
            cat=json.loads(path.read_bytes());cat['actor_context']['game']=actor_game
            cat['resource_context']['game']=resource_game
            path.write_text(json.dumps(cat,sort_keys=True)+'\n')
            q=QMP(binary,2,b'\x00',10,full_catalog=path)
            try:
                with q:pass
            except CheckFailure as exc:
                message=str(exc)
                if 'deadline' in message or 'SCUMM_FULL: actor and resource game bindings conflict' not in message:
                    raise
                expect(q.process.returncode if q.process else None,1,'mixed explicit game rejection')
            else:raise AssertionError('contradictory explicit game bindings admitted')
            cases.append(dict(actor_game=actor_game,resource_game=resource_game,passed=True))
    return cases


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    args=p.parse_args()
    if args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
        p.error('receipt must remain outside the source tree')
    digest=sha256(args.qemu.read_bytes()).hexdigest();results=[]
    for version in (1,2):
        for name in ('start_and_direction','stop','wide_frame','malformed_direction','invisible_assign','invalid_costume_index'):
            baseline=None
            for mask in range(4):
                result=run_case(args.qemu,version,mask,name)
                if baseline is None:baseline=result['logical']
                else:expect(result['logical'],baseline,'observation masks preserve asset state')
                results.append(result)
    rejections=reject_mixed_games(args.qemu)
    expect(sha256(args.qemu.read_bytes()).hexdigest(),digest,'binary unchanged')
    with args.output.open('x') as stream:
        json.dump(dict(schema='fdisbull-scumm-costume-native-1',binary_sha256=digest,
                       qualification=dict(authored=True,rendered=False,whole_game=False),cases=results,
                       startup_rejections=rejections),stream,indent=2)
        stream.write('\n')
    print('Costume native source/scene experiment passed: 48 version/case/mask contexts')


if __name__=='__main__':main()
