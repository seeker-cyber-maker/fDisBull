#!/usr/bin/env python3
"""Independent countdown-input checks; no wall-clock cadence is assumed.

script_v2.cpp:1475-1484 complements the encoded 24-bit delay.
script_v5.cpp:972-976 reads delayVariable through getVar. script.cpp:1462-1485
wakes paused scripts strictly below zero. scumm.cpp:2806-2809 supplies the
post-clamp decrement. The guest owner runs this finite authored driver.
SPDX-License-Identifier: GPL-2.0-or-later
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from test_native import QMP, expect, CheckFailure
from test_full_scheduler_native import make_catalog, start_pass, scheduler, check_trace, check_composition


def b(code):
    return bytes.fromhex(code)


def snapshot(q):
    return (q.state(), scheduler(q), json.loads(q.get('scumm-events3-json')))


def slot(q, ident):
    return next(row for row in scheduler(q)['slots'] if row['script_id']==ident)


def tick(q, delta, *, ident=None, epoch=None, error=False):
    current=scheduler(q)
    value=dict(epoch=current['clock_epoch'] if epoch is None else epoch,
               id=current['last_clock_id']+1 if ident is None else ident, delta=delta)
    before=q.state()
    q.set('scumm-full-clock',json.dumps(value),error=error)
    if not error:
        expect(q.state()['retired'],before['retired'],'clock input never retires an instruction')
        expect(q.state()['pc'],before['pc'],'clock input never moves active continuation')
    return value


def reject(q, value):
    before=snapshot(q)
    q.set('scumm-full-clock',value if isinstance(value,str) else json.dumps(value),error=True)
    expect(snapshot(q),before,'rejected clock leaves state, slots and observations unchanged')


def check_clock_rows(q,mask,accepted):
    rows=[row for row in json.loads(q.get('scumm-events3-json'))['records'] if row['phase']==4]
    if not mask&2:
        expect(rows,[],'disabled SCENE clock history')
        return
    expect(bool(rows),True,'committed countdown changes have CLOCK history')
    for row in rows:
        expect(row['channel'],1,'CLOCK is never DISASM')
        expect(row.get('opcode'),None,'CLOCK has no instruction opcode')
        expect(bool(row.get('bytes')),False,'CLOCK has no instruction bytes')
        expect(row.get('decoded'),None,'CLOCK has no decoded instruction')
        clock=row.get('clock_input')
        expect(isinstance(clock,dict),True,'CLOCK has explicit input identity')
        expect(clock in accepted,True,'CLOCK identifies an accepted input')
        if row.get('change',{}).get('domain')=='slot':
            expect(row['slot_generation']>0,True,'countdown affected-slot generation')


def waiting_live(q,scripts,views,path,mask):
    first=start_pass(q)
    expect((first['retired'],first['vars'][40],first['vars'][41],first['vars'][42]),
           (7,1,0,1),'paused child remains live while a distinct child executes')
    waiting=slot(q,2)
    expect((waiting['status'],waiting['delay'],waiting['pc']),(2,1,4),'paused complement delay')
    expect(slot(q,3)['slot']!=waiting['slot'],True,'paused slot cannot be reused')
    current=scheduler(q)
    for invalid in ('broken',dict(epoch=current['clock_epoch'],id=1,delta=16),
                    dict(epoch=current['clock_epoch'],id=1,delta=-1),
                    dict(epoch=current['clock_epoch'],id=1,delta=True),
                    dict(epoch=current['clock_epoch'],id=1,delta=1.0),
                    dict(epoch=current['clock_epoch'],id=True,delta=1),
                    dict(epoch=current['clock_epoch'],id=1,delta=1,extra=0)):
        reject(q,invalid)
    accepted=[tick(q,1)]
    expect((slot(q,2)['status'],slot(q,2)['delay']),(2,0),'exact zero stays paused')
    accepted.append(tick(q,0))
    expect((slot(q,2)['status'],slot(q,2)['delay']),(2,0),'zero decrement leaves zero paused')
    accepted.append(tick(q,1))
    expect((slot(q,2)['status'],slot(q,2)['delay']),(1,0),'strictly negative countdown wakes')
    reject(q,accepted[-1])
    reject(q,dict(epoch=current['clock_epoch']+1,id=4,delta=1))
    state=start_pass(q)
    expect((state['retired'],state['vars'][41]),(9,1),'woken child resumes exactly once')
    check_trace(q,views,mask)
    check_clock_rows(q,mask,accepted)
    check_composition(q,scripts,path)
    for reset in ('scumm-restart','system_reset'):
        old=scheduler(q)
        if reset=='system_reset':q.reset()
        else:q.set(reset,True)
        new=scheduler(q)
        expect(new['clock_epoch']>old['clock_epoch'],True,reset+' invalidates old clock epoch')
        reject(q,dict(epoch=old['clock_epoch'],id=old['last_clock_id']+1,delta=1))
        expect(start_pass(q)['vars'][40],1,reset+' reproduces live paused child')


def negative_delay(q,scripts,views,path,mask):
    state=start_pass(q)
    expect((state['retired'],state['vars'][40]),(5,1),'negative variable delay retires and remains live')
    expect((slot(q,2)['status'],slot(q,2)['delay']),(2,-2),'signed negative delay retained')
    accepted=[tick(q,0)]
    expect((slot(q,2)['status'],slot(q,2)['delay']),(1,0),'zero decrement wakes already-negative delay')
    expect(start_pass(q)['vars'][41],1,'negative-delay child resumes')
    check_trace(q,views,mask)
    check_clock_rows(q,mask,accepted)


def atomic_overflow(q,scripts,views,path,mask):
    state=start_pass(q)
    expect(state['retired'],22,'two independently paused children')
    expect((slot(q,2)['delay'],slot(q,3)['delay']),(1,-2147483648),'distinct signed countdowns')
    current=scheduler(q)
    reject(q,dict(epoch=current['clock_epoch'],id=1,delta=1))
    expect((slot(q,2)['delay'],slot(q,3)['delay']),(1,-2147483648),'later-slot overflow cannot mutate earlier slot')
    accepted=[tick(q,0,ident=1)]
    expect((slot(q,2)['status'],slot(q,2)['delay'],slot(q,3)['status'],slot(q,3)['delay']),
           (2,1,1,0),'rejected input did not consume its ID')
    expect(start_pass(q)['retired'],23,'only the successfully woken child runs')
    check_trace(q,views,mask)
    check_clock_rows(q,mask,accepted)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--qemu',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
        parser.error('receipt must remain outside checkout')
    minimum=b('1a320080')+b('da3232')*16+b('2b3200')
    cases=(
        (waiting_live,{1:b('4202420368280200'),2:b('2efeffff462900'),3:b('462a00')}),
        (negative_delay,{1:b('420268280200'),2:b('1a32feff2b32462900')}),
        (atomic_overflow,{1:b('4202420300'),2:b('2efeffff00'),3:minimum}),
    )
    binary_hash=sha256(args.qemu.read_bytes()).hexdigest()
    receipt=dict(schema='fdisbull-scumm-full-clock-test-1',binary_sha256=binary_hash,cases=[])
    for case,scripts in cases:
        for mask in range(4):
            with tempfile.TemporaryDirectory(prefix='scumm-full-clock-') as tmp:
                path,views=make_catalog(Path(tmp),scripts)
                try:
                    with QMP(args.qemu,2,scripts[1],10,full_catalog=path) as q:
                        q.set('scumm-observation-mask',mask);q.set('scumm-observation-capacity',4096)
                        case(q,scripts,views,path,mask)
                        check_composition(q,scripts,path)
                except Exception as exc:
                    raise CheckFailure(f'{case.__name__} mask={mask}: {exc}') from exc
                receipt['cases'].append(dict(case=case.__name__,version=2,mask=mask,passed=True))
    expect(sha256(args.qemu.read_bytes()).hexdigest(),binary_hash,'same binary throughout run')
    with args.output.open('x') as stream:
        json.dump(receipt,stream,indent=2);stream.write('\n')
    print(f"full countdown native contexts passed: {len(receipt['cases'])}")


if __name__=='__main__':main()
