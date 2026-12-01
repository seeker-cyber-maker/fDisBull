#!/usr/bin/env python3
"""Independent one-level early actor frame redirects through public CPU APIs.
SPDX-License-Identifier: GPL-2.0-or-later
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import tempfile

from test_actor_costume_native import asset,make_catalog,capture,active,expect_frame_zero
from test_native import QMP,expect


FIELDS=('init_frame','walk_frame','stand_frame','talk_start_frame','talk_stop_frame')
CASES=[('redirect_'+str(frame),frame,mapped,False,False)
       for frame,mapped in zip(range(56,61),(56,1,0,3,4))]
CASES += [('stand_self',None,58,True,False),('assert_62',56,62,False,True)]


def run_case(binary,version,mask,case):
    name,requested,mapped,stop,fault=case
    code=bytes((0x11,1,255 if stop else requested*4,0))
    with tempfile.TemporaryDirectory(prefix='scumm-redirect-native-') as tmp:
        path=make_catalog(Path(tmp),version,code,asset(version));cat=json.loads(path.read_bytes())
        ctx=cat['actor_context'];values=(56,1,58 if stop else 0,3,4)
        ctx['animation_frames']=[dict(id=i,**dict(zip(FIELDS,values))) for i in range(3)]
        for row in ctx['animation']:row['stand_frame']=values[2]
        if fault:ctx['animation_frames'][1]['init_frame']=62
        path.write_text(json.dumps(cat,sort_keys=True)+'\n')
        with QMP(binary,version,code,10,full_catalog=path) as q:
            q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
            _,_,before=capture(q,code,path);q.run();state,_,after=capture(q,code,path)
            if fault:
                expect((state['status'],state['fault'],state['pc'],state['retired']),(5,1,0,0),
                       'resolved source assertion is unretired')
                expect(active(after),active(before),'invalid mapped frame is atomic')
            else:
                expect((state['status'],state['pc'],state['retired']),(3,4,2),'redirect script completes')
                c=after['costume'][1];a=after['actors'][1]
                expect((c['anim_progress'],c['anim_counter'],c['frame_byte']),(0,0,mapped),
                       'redirect resolves once to the declared source frame')
                expect((a['need_redraw'],a['moving']),(True,0 if stop else 4),'redirect actor state')
                expect(after['resources'][0]['resident'],1,'redirect loads admitted costume')
                if mapped==0:expect_frame_zero(after,4)
                else:expect(c['frame'],[65535]*16,'missing animation leaves channels unchanged')
            rows=after['journal']['witnesses']
            expect(len([r for r in rows if r['channel']==0]),state['retired'] if mask&1 else 0,
                   'redirect DISASM retirement')
            if mask&2 and not fault:
                expect(any(r['channel']==1 and r['change']['domain']=='actor' and
                           r['change']['field']==32 and r['change']['after']==mapped for r in rows),
                       True,'SCENE includes actual mapped frame')
            for reset in ('software','system'):
                if reset=='software':q.set('scumm-restart',True)
                else:q.reset()
                _,_,restored=capture(q,code,path)
                expect(active(restored),active(before),reset+' preserves redirect context and restores mutable state')
            return dict(case=name,version=version,mask=mask,passed=True,requested=requested,mapped=mapped,
                        fault=fault,logical=active(after))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--qemu',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    args=p.parse_args()
    if args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
        p.error('receipt must remain outside source tree')
    digest=sha256(args.qemu.read_bytes()).hexdigest();results=[]
    for version in (1,2):
        for case in CASES:
            baseline=None
            for mask in range(4):
                result=run_case(args.qemu,version,mask,case)
                if baseline is None:baseline=result['logical']
                else:expect(result['logical'],baseline,'redirect mask invariance')
                results.append(result)
    expect(sha256(args.qemu.read_bytes()).hexdigest(),digest,'binary unchanged')
    with args.output.open('x') as stream:
        json.dump(dict(schema='fdisbull-scumm-redirect-native-1',binary_sha256=digest,cases=results,
                       qualification='authored one-level frame mapping; no rendering'),stream,indent=2)
        stream.write('\n')
    print('Actor redirect native experiment passed:56 version/case/mask contexts (8 assertion cases)')


if __name__=='__main__':main()
