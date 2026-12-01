#!/usr/bin/env python3
"""Independent authored full-profile global calls through public QMP.

The guest owner runs this finite driver. Expectations use pinned script.cpp
runScriptNested/executeScript/runAllScripts and script_v2 handler behavior.
V0-V2 do not set didexec, so an immediate yielded child in a higher slot can
run again later in the same pass. No portable executor is used as an oracle.
SPDX-License-Identifier: GPL-2.0-or-later
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import tempfile

from test_native import QMP, CheckFailure, expect, BUDGET, RETURN, FAULT, BLOCKED
from events3_composition import load_full_scheduler_views, compose_full_snapshot, compose_events3
from scene_composition import read_candidates


def digest(data):
    return sha256(data).hexdigest()


def make_catalog(base, scripts, root_id=1):
    rows = []
    for ident, code in scripts.items():
        if ident == root_id:
            continue
        name = f'script-{ident}.bin'
        (base / name).write_bytes(code)
        rows.append(dict(type='script', id=ident, size=len(code),
                         sha256=digest(code), path=name))
    root = scripts[root_id]
    catalog = dict(schema='fdisbull-scumm-full-catalog-1', version=2,
                   dialect='classic', code_size=len(root), code_sha256=digest(root),
                   variable_count=512, cutscene_exit_key=-1, game_hooks='none',
                   scheduler='v2-global-pass', root_script_id=root_id, resources=rows)
    path = base / 'catalog.json'
    path.write_text(json.dumps(catalog, sort_keys=True) + '\n')
    views = {1: (root_id, root)}
    views.update({i + 2: (row['id'], scripts[row['id']]) for i, row in enumerate(rows)})
    return path, views


def scheduler(q):
    result = json.loads(q.get('scumm-full-scheduler-json'))
    expect(result['schema'], 'fdisbull-scumm-full-scheduler-1', 'scheduler schema')
    return result


def start_pass(q):
    q.set('scumm-full-pass', True)
    return q.run()


def check_trace(q, views, mask):
    journal = json.loads(q.get('scumm-events3-json'))
    rows = [row for row in journal['records'] if row['channel'] == 0]
    expect(len(rows), q.state()['retired'] if mask & 1 else 0, 'complete retirement capture')
    for row in rows:
        source = row['source']
        ident, code = views[source['id']]
        raw = bytes.fromhex(row['bytes'])
        expect((source['kind'], source['resource_id'], source['code_sha256'],
                source['resource_sha256'], source['body_offset'], source['body_size']),
               (3, ident, digest(code), digest(code), 0, len(code)), 'retirement source view')
        expect(code[row['pc']:row['pc'] + len(raw)], raw, 'retirement immutable bytes')
        expect(row['phase'] in (0, 2), True, 'only completed instructions retire')
        expect(row['slot_generation'] > 0, True, 'historical slot generation')
    return rows


def check_resources(q, scripts, catalog_path):
    state = q.state()
    resources = json.loads(q.get('scumm-full-resources-json'))
    expect(resources['catalog_sha256'], digest(catalog_path.read_bytes()), 'resource catalog identity')
    for key in ('epoch', 'control_generation', 'retired', 'pc', 'view_id'):
        expect(resources[key], state[key], 'resource snapshot checkpoint ' + key)
    for resource in resources['resources']:
        code = scripts[resource['id']]
        expect((resource['size'], resource['sha256']), (len(code), digest(code)), 'resource identity')
    return resources


def check_composition(q, scripts, path):
    state = q.state()
    resources = check_resources(q, scripts, path)
    bank = load_full_scheduler_views(root_code=scripts[1], catalog_bytes=path.read_bytes(),
        state=state, resources=resources, root_view_id=1,
        script_bytes={ident: code for ident, code in scripts.items() if ident != 1})
    scene = compose_full_snapshot(code=scripts[1], catalog_bytes=path.read_bytes(), state=state,
                                  objects=None, bank=bank, resources=resources)
    expect(scene['scaffold']['variables'], state['vars'], 'composed current variables')
    expect(scene['scaffold']['resources'], resources['resources'], 'composed current resources')
    compose_events3(bank=bank, journal=json.loads(q.get('scumm-events3-json')), scene=state)
    return bank


def immediate(q, scripts, views, base, path, mask):
    bank = check_composition(q, scripts, path)
    graph = read_candidates(q, bank, source=('view', 1))
    expect(len(graph['nodes']), 5, 'CPU parsing discovers both direct-call bodies')
    expect({node['source']['id'] for node in graph['nodes']}, {1, 2}, 'source graph retains both views')
    state = start_pass(q)
    expect((state['status'], state['retired'], state['vars'][40]), (RETURN, 5, 2),
           'child assignment precedes caller increment')
    expect(scheduler(q)['pass_active'], False, 'completed pass')
    rows = check_trace(q, views, mask)
    if mask & 1:
        expect([row['source']['resource_id'] for row in rows], [1, 2, 2, 1, 1],
               'same-PC sources preserve execution order')
    resources = check_resources(q, scripts, path)
    expect(resources['resources'][0]['resident'], True, 'executed script becomes resident')
    for reset in ('scumm-restart', 'system_reset'):
        if reset == 'system_reset':
            q.reset()
        else:
            q.set(reset, True)
        expect(q.state()['vars'][40], 0, reset + ' clears global variables')
        expect(json.loads(q.get('scumm-full-resources-json'))['resources'][0]['resident'],
               False, reset + ' clears logical residency')
        expect(start_pass(q)['vars'][40], 2, reset + ' replay preserves source views')
        check_trace(q, views, mask)


def child_yield(q, scripts, views, base, path, mask):
    first = start_pass(q)
    expect((first['retired'], first['vars'][40], first['vars'][41]), (7, 1, 2),
           'yielded higher slot runs later in the same early-version pass')
    root = next(slot for slot in scheduler(q)['slots'] if slot['script_id'] == 1)
    expect((root['status'], root['pc']), (1, 5), 'yielded root retains continuation')
    second = start_pass(q)
    expect((second['retired'], second['vars'][40], second['vars'][41]), (8, 1, 2),
           'next pass resumes root without repeating effects')
    check_trace(q, views, mask)


def budget(q, scripts, views, base, path, mask):
    q.set('scumm-step-budget', 1)
    q.set('scumm-full-pass', True)
    expected = ((1, 2, 0), (2, 2, 2), (3, 1, 2), (4, 1, 4), (5, 1, 5))
    for retired, active, pc in expected:
        state = q.run()
        expect((state['retired'], state['active_script_id'], state['pc']),
               (retired, active, pc), 'one-instruction budget across views')
        expect(state['status'], RETURN if retired == 5 else BUDGET, 'budget boundary status')
    expect((state['vars'][40], state['vars'][41]), (1, 1), 'budget effects exactly once')
    check_trace(q, views, mask)


def high_id(q, scripts, views, base, path, mask):
    state = start_pass(q)
    expect((state['retired'], state['vars'][40], state['vars'][41]), (5, 257, 1),
           'full-width script target 257 does not narrow to 1')
    check_trace(q, views, mask)


def missing(q, scripts, views, base, path, mask):
    state = start_pass(q)
    expect((state['status'], state['pc'], state['retired'], state['vars'][40]),
           (BLOCKED, 0, 0, 0), 'missing child leaves start unretired')
    expect(q.run()['retired'], 0, 'cont cannot bypass absent child')
    q.set('scumm-full-pass', True, error=True)
    check_trace(q, views, mask)


def child_fault(q, scripts, views, base, path, mask):
    state = start_pass(q)
    expect((state['status'], state['fault'], state['active_script_id'], state['pc'], state['retired']),
           (FAULT, 2, 2, 0, 1), 'truncated child faults in its own view')
    expect(state['vars'][40], 0, 'fault does not return to caller')
    expect(q.run()['retired'], 1, 'fault remains latched')
    q.set('scumm-full-pass', True, error=True)
    check_trace(q, views, mask)


def source_query(q, scripts, views, base, path, mask):
    before = q.state()
    events = q.get('scumm-events3-json')
    (base / 'script-2.bin').write_bytes(b'\xff' * len(scripts[2]))
    q.set('scumm-full-source-view', 2)
    q.set('scumm-source-pc', 0)
    page = json.loads(q.get('scumm-full-source-decode-json'))
    expect((page['source']['id'], page['source']['resource_id'], page['source']['code_sha256']),
           (2, 2, digest(scripts[2])), 'stopped inactive source identity')
    expect(page['records'][0]['bytes'], '4629', 'source backing is immutable after admission')
    expect(q.state(), before, 'inactive decode preserves execution state')
    expect(q.get('scumm-events3-json'), events, 'inactive decode preserves journal')
    q.set('scumm-full-source-view', 0)
    state = start_pass(q)
    expect((state['vars'][40], state['vars'][41]), (1, 1), 'queries and backing changes do not change execution')
    check_trace(q, views, mask)


def pending_child(q, scripts, views, base, path, mask):
    state = start_pass(q)
    pending = json.loads(q.get('scumm-full-pending-json'))
    expect((state['status'], state['active_script_id'], state['pc'], state['retired']),
           (7, 2, 0, 1), 'child random input suspends before retirement')
    expect((pending['view_id'], pending['resource_id'], pending['slot_generation'] > 0),
           (2, 2, True), 'request binds child source and generation')
    before = q.state()
    q.run()
    after = q.state()
    for key in ('status', 'pc', 'retired', 'vars', 'active_script_id', 'active_slot',
                'active_slot_generation', 'view_id'):
        if key in before:
            expect(after[key], before[key], 'unanswered child request preserves ' + key)
    q.set('scumm-full-random-reply', json.dumps(dict(id=pending['id'], epoch=pending['epoch'], value=4)))
    state = q.run()
    expect((state['retired'], state['vars'][40], state['vars'][41]), (5, 1, 4),
           'child completion returns once to caller')
    check_trace(q, views, mask)


def long_child(q, scripts, views, base, path, mask):
    q.set('scumm-step-budget', 3)
    middle = start_pass(q)
    expect((middle['status'], middle['retired'], middle['active_script_id'], middle['pc']),
           (BUDGET, 3, 2, len(scripts[2]) - 1), 'long instruction stops in child body')
    check_composition(q, scripts, path)
    state = q.run()
    expect((state['retired'], state['vars'][40], state['vars'][100], state['vars'][354]),
           (6, 1, -1, 32767), 'cross-page child range and caller continuation')
    check_trace(q, views, mask)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--qemu', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
        parser.error('receipt must remain outside the checkout')
    range_payload = bytes.fromhex('ffff') + bytes(506) + bytes.fromhex('ff7f')
    page_child = bytes.fromhex('18fb0f') + b'\xee' * 4091 + bytes.fromhex('a664ff') + range_payload + b'\x00'
    cases = (
        (immediate, {1: bytes.fromhex('4202462800'), 2: bytes.fromhex('1a28010000')}),
        (child_yield, {1: bytes.fromhex('420246288000'), 2: bytes.fromhex('462980462900')}),
        (budget, {1: bytes.fromhex('4202462800'), 2: bytes.fromhex('462900')}),
        (high_id, {1: bytes.fromhex('1a280101c22800'), 257: bytes.fromhex('462900')}),
        (missing, {1: bytes.fromhex('4202462800')}),
        (child_fault, {1: bytes.fromhex('4202462800'), 2: bytes.fromhex('1a28ff')}),
        (source_query, {1: bytes.fromhex('4202462800'), 2: bytes.fromhex('462900')}),
        (pending_child, {1: bytes.fromhex('4202462800'), 2: bytes.fromhex('16290900')}),
        (long_child, {1: bytes.fromhex('4202462800'), 2: page_child}),
    )
    receipt = dict(schema='fdisbull-scumm-full-scheduler-test-1', binary_sha256=digest(args.qemu.read_bytes()), cases=[])
    for case, scripts in cases:
        for mask in range(4):
            with tempfile.TemporaryDirectory(prefix='scumm-full-scheduler-') as tmp:
                base = Path(tmp)
                path, views = make_catalog(base, scripts)
                try:
                    with QMP(args.qemu, 2, scripts[1], 10, full_catalog=path) as q:
                        q.set('scumm-observation-mask', mask)
                        q.set('scumm-observation-capacity', 4096)
                        case(q, scripts, views, base, path, mask)
                        check_composition(q, scripts, path)
                except Exception as exc:
                    raise CheckFailure(f'{case.__name__} mask={mask}: {exc}') from exc
                receipt['cases'].append(dict(case=case.__name__, version=2, mask=mask, passed=True))
    expect(digest(args.qemu.read_bytes()), receipt['binary_sha256'], 'same binary throughout run')
    with args.output.open('x') as stream:
        json.dump(receipt, stream, indent=2)
        stream.write('\n')
    print(f"full scheduler native contexts passed: {len(receipt['cases'])}")


if __name__ == '__main__':
    main()
