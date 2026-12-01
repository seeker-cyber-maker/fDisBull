#!/usr/bin/env python3
"""Independent source-ordered visible costume room-zero scene experiment.

The moving and nonzero-room cases are dependency tests, not execution coverage.
SPDX-License-Identifier: GPL-2.0-or-later
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile

from actor_presentation_composition import compose_actor_presentation,SceneInputError
from scene_composition import read_candidates
from test_actor_costume_native import asset,make_catalog,capture,active
from test_native import QMP,expect


CASES=(
    ('direct',b'',bytes.fromhex('13010204'),2,2),
    ('wide256',bytes.fromhex('1a280001'),bytes.fromhex('53012804'),256,3),
    ('wide65537',bytes.fromhex('1a28ff7f5a28ff7f5a280300'),bytes.fromhex('53012804'),1,5),
    ('negative',bytes.fromhex('1a28ffff'),bytes.fromhex('53012804'),65535,3),
    ('moving',b'',bytes.fromhex('13010204'),None,0),
    ('nonzero_room',b'',bytes.fromhex('13010204'),None,0),
)


def capture_visible(q,code,path):
    state,bank,packet=capture(q,code,path)
    packet['presentation']=compose_actor_presentation(catalog_bytes=path.read_bytes(),state=state,bank=bank,
        presentation=json.loads(q.get('scumm-full-actor-presentation-json')))
    return state,bank,packet


def logical(packet):
    result=active(packet);result['presentation']=deepcopy(packet['presentation']['actors'])
    return result


def run_case(binary,version,mask,case):
    name,prefix,operation,costume,retired=case;code=prefix+operation+b'\x00';pc=len(prefix)
    with tempfile.TemporaryDirectory(prefix='scumm-visible-native-') as tmp:
        path=make_catalog(Path(tmp),version,code,asset(version));cat=json.loads(path.read_bytes());ctx=cat['actor_context']
        ctx['current_room']=2 if name=='nonzero_room' else 0
        ctx['actors'][1].update(visible=True,need_redraw=True,moving=4 if name=='moving' else 0,costume=7)
        ctx['palette']=[9]*768
        ctx['costume_presentation']=[dict(id=i,need_bg_reset=False) for i in range(3)]
        ctx['costume_state'][1].update(sound_counter=5,sound_pos=6,anim_type=[1]*16,
            current=[2]*16,start=[3]*16,end=[4]*16,frame=[5]*16)
        path.write_text(json.dumps(cat,sort_keys=True)+'\n')
        with QMP(binary,version,code,10,full_catalog=path) as q:
            q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
            _,bank,before=capture_visible(q,code,path);graph=read_candidates(q,bank)
            candidate=next(c for c in graph['scene_candidates'] if c['anchor']['pc']==pc)
            expect(candidate['effect_domains'],['actor','resource'],'visible assignment source domains')
            expect(next(d for d in candidate['effect_details'] if d['condition']=='visible_costume_load'),dict(domain='resource',access='read_write',
                condition='visible_costume_load',target_operand=1),'source costume resource operand')
            expect(q.state()['retired'],0,'visible scene parsing does not execute')
            q.run();state,bank,after=capture_visible(q,code,path)
            if costume is None:
                expect((state['status'],state['pc'],state['retired']),(6,0,0),'unsupported visible path unretired')
                expect(logical(after),logical(before),'visible dependency has no partial mutation')
                q.run();again,_,same=capture_visible(q,code,path)
                expect((again['status'],again['pc'],again['retired']),(6,0,0),'repeated dependency stable')
                expect(logical(same),logical(before),'repeated dependency preserves all state')
                expect(same['journal']['witnesses'],after['journal']['witnesses'],'dependency adds no completion')
            else:
                expect((state['status'],state['pc'],state['retired']),(3,len(code),retired),'visible room-zero completion')
                a=after['actors'][1];c=after['costume'][1]
                expect((a['costume'],a['visible'],a['need_redraw'],a['moving']),(costume,False,False,0),'hide/assign/show-zero state')
                expect(after['presentation']['actors'][1]['need_bg_reset'],True,'background reset intent')
                expect((c['needs_init'],c['anim_counter'],c['sound_counter'],c['sound_pos'],c['stopped'],c['anim_progress'],c['frame_byte']),
                       (True,0,0,0,0,7,5),'reset costume counters while retaining progress/frame')
                expect(c['anim_type'],[0]*16,'reset animation types')
                expect(all(c[k]==[65535]*16 for k in ('current','start','end','frame')),True,'reset every costume channel')
                expect(after['palette'][256:272],list(range(16)) if version==2 else [9]*16,'visible versioned palette')
                expect(after['resources'],before['resources'],'show room-zero does not load any resource')
                if mask&2:
                    effects=[r['change'] for r in after['journal']['witnesses'] if r['channel']==1 and r['pc']==pc]
                    expect([r['field'] for r in effects[:8]],[26,7,28,29,15,38,27,30],'source hide/reset order')
                    fields=[r['field'] for r in effects];assignment=fields.index(4)
                    expect(assignment>max(i for i,f in enumerate(fields) if 33<=f<=37),True,'visible channels reset before assignment')
                    if version==2:expect(min(i for i,f in enumerate(fields) if f==25)>assignment,True,'palette after assignment')
                    expect(all(r['source_id']==0 and r['source_sha256']==sha256(path.read_bytes()).hexdigest() for r in effects),
                           True,'visible changes bind admitted state context')
            rows=after['journal']['witnesses']
            expect(len([r for r in rows if r['channel']==0]),retired if mask&1 else 0,'visible DISASM retirement')
            native=json.loads(q.get('scumm-full-actor-presentation-json'))
            for bad_kind in ('flag','bool_id','checkpoint','digest'):
                bad=deepcopy(native)
                if bad_kind=='flag':bad['actors'][1]['need_bg_reset']=not bad['actors'][1]['need_bg_reset']
                elif bad_kind=='bool_id':bad['actors'][1]['id']=True
                elif bad_kind=='checkpoint':bad['retired']+=1
                else:bad['actor_presentation_sha256']='0'*64
                try:compose_actor_presentation(catalog_bytes=path.read_bytes(),state=state,bank=bank,presentation=bad)
                except SceneInputError:pass
                else:raise AssertionError('altered presentation admitted: '+bad_kind)
            for reset in ('software','system'):
                if reset=='software':q.set('scumm-restart',True)
                else:q.reset()
                _,_,restored=capture_visible(q,code,path)
                expect(logical(restored),logical(before),reset+' restores visible presentation state')
            return dict(case=name,version=version,mask=mask,passed=True,executed=costume is not None,
                        code_sha256=sha256(code).hexdigest(),logical=logical(after))


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--qemu',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True);args=p.parse_args()
    if args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]):p.error('receipt must remain outside source')
    digest=sha256(args.qemu.read_bytes()).hexdigest();results=[]
    for version in (1,2):
        for case in CASES:
            baseline=None
            for mask in range(4):
                result=run_case(args.qemu,version,mask,case)
                if baseline is None:baseline=result['logical']
                else:expect(result['logical'],baseline,'visible mask invariance')
                results.append(result)
    expect(sha256(args.qemu.read_bytes()).hexdigest(),digest,'binary unchanged')
    with args.output.open('x') as stream:
        json.dump(dict(schema='fdisbull-scumm-visible-native-1',binary_sha256=digest,cases=results,
                       qualification='32 authored execution contexts;16 dependency contexts; no rendering'),stream,indent=2)
        stream.write('\n')
    print('Visible room-zero native checks passed:32 execution +16 dependency contexts')


if __name__=='__main__':main()
