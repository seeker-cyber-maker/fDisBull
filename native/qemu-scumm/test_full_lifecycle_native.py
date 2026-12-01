#!/usr/bin/env python3
"""Independent authored global lifecycle and stale-generation checks.

Pinned script.cpp:runScript/stopScript/runScriptNested/isScriptRunning and
script_v2.cpp:stopScriptCommon/o2_chainScript define these expectations.
The guest owner runs this finite driver; it contains no execution oracle.
SPDX-License-Identifier: GPL-2.0-or-later
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from test_native import QMP, expect, CheckFailure, BUDGET, RETURN
from test_full_scheduler_native import make_catalog, start_pass, scheduler, check_trace, check_composition


def b(code):
    return bytes.fromhex(code)


CASES = (
    ('stop_self_zero', {1:b('4202462800'), 2:b('6200462900')}, {40:1,41:0}, 4, RETURN),
    ('stop_caller', {1:b('4202462800'), 2:b('6201462900')}, {40:0,41:1}, 4, RETURN),
    ('stop_missing', {1:b('6209462800')}, {40:1}, 3, RETURN),
    ('stop_grandparent_child', {1:b('4202462800'), 2:b('4203462900'), 3:b('6202462a00')},
     {40:1,41:0,42:1}, 7, RETURN),
    ('chain_child', {1:b('4202462800'), 2:b('4a03462900'), 3:b('462a00')},
     {40:1,41:0,42:1}, 6, RETURN),
    ('chain_zero', {1:b('4202462800'), 2:b('4a00462900')}, {40:1,41:0}, 4, RETURN),
    ('running_getter', {1:b('68280242026829026202682a02682b0100'), 2:b('808000')},
     {40:0,41:1,42:0,43:1}, 8, RETURN),
    ('same_view_restart', {1:b('4201462800')}, {40:0}, 8, BUDGET),
    ('same_view_chain', {1:b('4202462800'), 2:b('4a02462900')}, {40:0,41:0}, 8, BUDGET),
)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--qemu',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
        parser.error('receipt must remain outside checkout')
    binary_hash=sha256(args.qemu.read_bytes()).hexdigest()
    receipt=dict(schema='fdisbull-scumm-full-lifecycle-test-1',binary_sha256=binary_hash,cases=[])
    for name,scripts,values,retired,status in CASES:
        for mask in range(4):
            with tempfile.TemporaryDirectory(prefix='scumm-full-lifecycle-') as tmp:
                path,views=make_catalog(Path(tmp),scripts)
                try:
                    with QMP(args.qemu,2,scripts[1],10,full_catalog=path) as q:
                        q.set('scumm-observation-mask',mask)
                        q.set('scumm-observation-capacity',4096)
                        if status==BUDGET:
                            q.set('scumm-step-budget',retired)
                        state=start_pass(q)
                        expect((state['status'],state['retired']),(status,retired),name+' retirement boundary')
                        for index,value in values.items():
                            expect(state['vars'][index],value,name+f' variable {index}')
                        if status==BUDGET:
                            target=1 if name=='same_view_restart' else 2
                            expect((state['active_script_id'],state['pc']),(target,0),
                                   name+' replacement keeps interpreter PC at entry')
                            active=next(s for s in scheduler(q)['slots']
                                        if s['slot']==state['active_slot'])
                            expect(active['generation']>1,True,name+' replaced slot generation')
                        check_trace(q,views,mask)
                        check_composition(q,scripts,path)
                except Exception as exc:
                    raise CheckFailure(f'{name} mask={mask}: {exc}') from exc
                receipt['cases'].append(dict(case=name,version=2,mask=mask,passed=True))
    expect(sha256(args.qemu.read_bytes()).hexdigest(),binary_hash,'same binary throughout run')
    with args.output.open('x') as stream:
        json.dump(receipt,stream,indent=2);stream.write('\n')
    print(f"full lifecycle native contexts passed: {len(receipt['cases'])}")


if __name__=='__main__':
    main()
