#!/usr/bin/env python3
"""Authored native QMP qualification for full SCUMM resource authority.

The guest owner runs this finite fixture against the immutable authored QEMU
binary. All resource bytes here are tiny generated sentinels, not game assets.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile
from typing import Any

def locate_source() -> Path:
    for candidate in Path(__file__).resolve().parents:
        if (candidate / 'native/qemu-scumm/test_native.py').exists():
            return candidate
        if ((candidate / 'test_native.py').exists() and
                (candidate / 'overlay/target/scumm').is_dir()):
            return candidate.parents[1]
    raise RuntimeError('could not locate the fDisBull source checkout')


SOURCE = locate_source()
NATIVE = SOURCE / 'native/qemu-scumm'
sys.path.insert(0, str(NATIVE))

from test_native import QMP, CheckFailure, expect  # noqa: E402
from events3_composition import load_full_scheduler_views, compose_events3  # noqa: E402
from resource_context_composition import bind_resource_context  # noqa: E402

RESOURCE_STATUS = {
    'ok': 0, 'already_resident': 2, 'zero_id': 3, 'zero_selector': 4,
    'unsupported_type': 5, 'no_offset': 7, 'backing_unavailable': 9,
    'source_load_invalid_index': 18, 'lock_invalid_noop': 19,
    'context_missing': 20,
}
FAULT, BLOCKED, RETURN = 5, 6, 3
KINDS = {'costume': (0, 2), 'room': (1, 3), 'script': (2, 5), 'sound': (3, 6)}


def digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def available_row(base: Path, name: str, ident: int, data: bytes,
                  *, resident: bool = False, locked: bool = False,
                  body: bytes | None = None) -> dict[str, Any]:
    (base / name).write_bytes(data)
    row: dict[str, Any] = {
        'id': ident, 'backing': 'available', 'size': len(data),
        'sha256': digest(data), 'path': name,
        'initial_resident': resident, 'initial_locked': locked,
    }
    if body is not None:
        if not data.startswith(body):
            raise ValueError('alias body must be an exact resource subspan')
        row.update(body_offset=0, body_size=len(body), body_sha256=digest(body))
    return row


def row_with_backing(ident: int, backing: str, *, size: int = 0,
                     sha: str | None = None, resident: bool = False,
                     locked: bool = False) -> dict[str, Any]:
    row: dict[str, Any] = {'id': ident, 'backing': backing, 'size': size,
                            'initial_resident': resident, 'initial_locked': locked}
    if backing != 'no_offset':
        row['sha256'] = sha or digest(b'known-unavailable-source')
    return row


def make_catalog(base: Path, root_code: bytes, *, rows: dict[str, list[dict[str, Any]]] | None = None,
                 child_code: bytes | None = None, game: str = 'other',
                 script_count: int = 512, bounds: dict[str, bool] | None = None,
                 complete: dict[str, bool] | None = None,
                 corrupt_root_body: bool = False, alias_child: bool = True) -> Path:
    rows = {name: list((rows or {}).get(name, []))
            for name in ('costume', 'room', 'script', 'sound')}
    root_row = available_row(base, 'root-script.bin', 1, root_code,
                             resident=True, body=root_code)
    if corrupt_root_body:
        root_row['body_sha256'] = '0' * 64
    rows['script'].insert(0, root_row)
    aliases = [{'resource_id': 1, 'script_id': 1}]
    outer_resources = []
    if child_code is not None:
        if alias_child:
            row = available_row(base, 'child-script.bin', 2, child_code,
                                resident=False, body=child_code)
            rows['script'].append(row)
            aliases.append({'resource_id': 2, 'script_id': 2})
        else:
            (base / 'child-script.bin').write_bytes(child_code)
        outer_resources.append({'type': 'script', 'id': 2, 'size': len(child_code),
                                'sha256': digest(child_code), 'path': 'child-script.bin'})
    counts = {'costume': 32, 'room': 256, 'script': script_count, 'sound': 32}
    bounds = bounds or {name: True for name in counts}
    complete = complete or {name: False for name in counts}
    tables = {}
    for name, count in counts.items():
        tables[name] = {'count': count, 'bounds_known': bounds[name],
                        'entries_complete': complete[name], 'rows': rows[name]}
    context = {'schema': 'fdisbull-scumm-full-resources-1', 'game': game,
               'tables': tables, 'script_aliases': aliases}
    catalog = {
        'schema': 'fdisbull-scumm-full-catalog-1', 'version': 2,
        'dialect': 'classic', 'code_size': len(root_code),
        'code_sha256': digest(root_code), 'variable_count': 256,
        'cutscene_exit_key': -1, 'game_hooks': 'none',
        'scheduler': 'v2-global-pass', 'root_script_id': 1,
        'resources': outer_resources, 'resource_context': context,
    }
    path = base / 'catalog.json'
    path.write_text(json.dumps(catalog, sort_keys=True) + '\n')
    return path


def make_simple_catalog(base: Path, code: bytes) -> Path:
    path = base / 'catalog.json'
    path.write_text(json.dumps({
        'schema': 'fdisbull-scumm-full-catalog-1', 'version': 2,
        'dialect': 'classic', 'code_size': len(code), 'code_sha256': digest(code),
        'variable_count': 256, 'cutscene_exit_key': -1, 'game_hooks': 'none',
        'resources': [],
    }, sort_keys=True) + '\n')
    return path


def context_packet(q: QMP, code: bytes, catalog_path: Path,
                   child_code: bytes | None = None):
    state = json.loads(q.get('scumm-full-state-json'))
    catalog_bytes = catalog_path.read_bytes()
    resources = json.loads(q.get('scumm-full-resources-json'))
    views = load_full_scheduler_views(root_code=code, catalog_bytes=catalog_bytes,
        state=state, resources=resources, root_view_id=1,
        script_bytes={} if child_code is None else {2: child_code})
    wrapper = json.loads(q.get('scumm-full-resource-context-json'))
    bank, snapshot = bind_resource_context(catalog_bytes=catalog_bytes,
        state=state, wrapper=wrapper, bank=views)
    journal = json.loads(q.get('scumm-events3-json'))
    composed = compose_events3(bank=bank, journal=journal, scene=state) if state['mask'] else None
    return state, wrapper, snapshot, composed


def run_root(binary: Path, code: bytes, catalog_path: Path, mask: int,
             *, child_code: bytes | None = None):
    with QMP(binary, 2, code, 10, full_catalog=catalog_path) as q:
        q.set('scumm-observation-mask', mask)
        q.set('scumm-observation-capacity', 512)
        q.set('scumm-full-pass', True)
        q.run()
        state, wrapper, snapshot, composed = context_packet(q, code, catalog_path, child_code)
        return state, wrapper, snapshot, composed


def assert_resource_status(state: dict[str, Any], status: int, label: str) -> None:
    expect(state['resource_status'], status, label + ' resource status')


def test_direct_matrix(binary: Path, base: Path, receipt: dict[str, Any]) -> None:
    for name, (scumm_kind, kind_nibble) in KINDS.items():
        for operation, low in (('load', 1), ('lock', 3), ('unlock', 2)):
            for mask in range(4):
                with tempfile.TemporaryDirectory(prefix='scumm-resource-direct-') as temp:
                    case = Path(temp)
                    ident = 3
                    data = bytes((0xA0 + scumm_kind, 0x55, 0xCC))
                    row = available_row(case, f'{name}-3.bin', ident, data,
                                        resident=False, locked=(operation == 'unlock'))
                    code = bytes((0x0C, ident, (kind_nibble << 4) | low, 0x00))
                    catalog = make_catalog(case, code, rows={name: [row]})
                    state, wrapper, snap, composed = run_root(binary, code, catalog, mask)
                    expected = RESOURCE_STATUS['ok']
                    assert_resource_status(state, expected, f'{name} {operation} mask={mask}')
                    resource = next(r for r in snap['resources']
                                    if (r['scumm_type'], r['id']) == (scumm_kind, ident))
                    expect((resource['resident'], resource['locked']),
                           (1, 1 if operation == 'lock' else 0) if operation == 'load' else
                           (0, operation == 'lock'), f'{name} {operation} state')
                    if mask & 2:
                        changes = [w['change'] for w in composed['witnesses'] if w.get('channel') == 1]
                        target = [c for c in changes if c.get('domain') == 'resource' and
                                  c.get('field') == (5 if operation == 'load' else 6) and
                                  c.get('subject') == (scumm_kind << 16) | ident]
                        expect(len(target), 1, f'{name} {operation} typed resource witness')
                        expect(target[0]['source_sha256'], digest(data), 'resource witness SHA')
                    receipt['cases'].append({'kind': name, 'operation': operation, 'mask': mask,
                                             'status': expected, 'passed': True})


def test_noops_without_context(binary: Path, receipt: dict[str, Any]) -> None:
    for selector, expected, label in ((0x21, 3, 'zero ID'), (0x20, 4, 'zero selector'),
                                      (0x41, 5, 'unsupported type')):
        code = bytes((0x0C, 0, selector, 0))
        for mask in range(4):
            with tempfile.TemporaryDirectory(prefix='scumm-resource-no-context-') as temp:
                catalog = make_simple_catalog(Path(temp), code)
                with QMP(binary, 2, code, 10, full_catalog=catalog) as q:
                    q.set('scumm-observation-mask', mask)
                    q.set('scumm-observation-capacity', 128)
                    q.run()
                    state = json.loads(q.get('scumm-full-state-json'))
                    assert_resource_status(state, expected, label)
                    expect((state['status'], state['pc']), (RETURN, len(code)), label + ' retirement')
                    receipt['cases'].append({'case': 'no-context-' + label, 'mask': mask,
                                             'status': expected, 'passed': True})


def test_source_metadata(binary: Path, receipt: dict[str, Any]) -> None:
    programs = (
        ('zero-id-noop', bytes((0x0C, 0, 0x21, 0)), 0,
         ['none'], 'none', None),
        # Prior instructions set variable 20 to 257; this row is static source
        # metadata, so the operand remains a possible resource subject.
        ('variable-id-resource-potential', bytes.fromhex('1a1401018c145100'), 4,
         ['resource'], 'write', 0),
    )
    for label, code, pc, domains, access, subject in programs:
        with tempfile.TemporaryDirectory(prefix='scumm-resource-source-metadata-') as temp:
            catalog = make_catalog(Path(temp), code, script_count=300)
            with QMP(binary, 2, code, 10, full_catalog=catalog) as q:
                q.set('scumm-source-pc', pc)
                decoded = json.loads(q.get('scumm-full-source-decode-json'))
                record = decoded['records'][0]
                expect(record['effect_domains'], domains, label + ' domains')
                expect(record['effect_access'], access, label + ' access')
                expect(record['subject_operand'], subject, label + ' subject operand')
                receipt['cases'].append({'case': label, 'effect_domains': domains,
                    'effect_access': access, 'subject_operand': subject, 'passed': True})


def test_bounds_and_sparse(binary: Path, receipt: dict[str, Any]) -> None:
    cases = (
        ('known-invalid-load', 0x0C, bytes((0x0C, 200, 0x21, 0)), 0x21,
         RESOURCE_STATUS['source_load_invalid_index'], FAULT, 8, []),
        ('known-invalid-lock', 0x0C, bytes((0x0C, 200, 0x23, 0)), 0x23,
         RESOURCE_STATUS['lock_invalid_noop'], RETURN, 0, []),
        ('no-offset-load', 0x0C, bytes((0x0C, 5, 0x21, 0)), 0x21,
         RESOURCE_STATUS['no_offset'], RETURN, 0,
         [row_with_backing(5, 'no_offset')]),
        ('unavailable-load', 0x0C, bytes((0x0C, 6, 0x21, 0)), 0x21,
         RESOURCE_STATUS['backing_unavailable'], BLOCKED, 0,
         [row_with_backing(6, 'unavailable', size=3)]),
        ('sparse-in-range-load', 0x0C, bytes((0x0C, 7, 0x21, 0)), 0x21,
         RESOURCE_STATUS['context_missing'], BLOCKED, 0, []),
    )
    for label, _op, code, _selector, status, state_status, fault, rows in cases:
        for mask in range(4):
            with tempfile.TemporaryDirectory(prefix='scumm-resource-bounds-') as temp:
                case = Path(temp)
                catalog = make_catalog(case, code,
                    rows={'costume': rows}, complete={x: False for x in KINDS},
                    bounds={x: True for x in KINDS})
                with QMP(binary, 2, code, 10, full_catalog=catalog) as q:
                    q.set('scumm-observation-mask', mask)
                    q.set('scumm-observation-capacity', 128)
                    q.set('scumm-full-pass', True)
                    state = q.run()
                    assert_resource_status(state, status, label)
                    expect((state['status'], state['fault']), (state_status, fault), label + ' CPU outcome')
                    receipt['cases'].append({'case': label, 'mask': mask, 'status': status,
                                             'cpu_status': state_status, 'fault': fault,
                                             'passed': True})


def test_full_width_variable_ids(binary: Path, receipt: dict[str, Any]) -> None:
    # The opcode stores only a one-byte variable index. The resource service
    # must preserve that variable's resolved signed 32-bit value.
    programs = (
        ('257-valid', bytes.fromhex('1a1401018c145100'), 257, True),
        ('65536-wraps-to-zero-noop', bytes.fromhex('1a14ff7f5a14ff7f5a1402008c145100'), 65536, False),
        ('negative-invalid', bytes.fromhex('1a140000c6148c145100'), -1, False),
    )
    for label, code, value, valid in programs:
        for mask in range(4):
            with tempfile.TemporaryDirectory(prefix='scumm-resource-wide-') as temp:
                case = Path(temp)
                rows = {'script': [available_row(case, 'script-257.bin', 257,
                         b'\x51\x25\x7f', resident=False)]} if valid else {}
                catalog = make_catalog(case, code, rows=rows, script_count=300)
                with QMP(binary, 2, code, 10, full_catalog=catalog) as q:
                    q.set('scumm-observation-mask', mask)
                    q.set('scumm-observation-capacity', 128)
                    q.set('scumm-full-pass', True)
                    state = q.run()
                    expect(state['vars'][20], value, label + ' full-width variable value')
                    if valid:
                        assert_resource_status(state, RESOURCE_STATUS['ok'], label)
                        entry = next(r for r in json.loads(q.get('scumm-full-resource-context-json'))['state']['resources']
                                     if r['kind'] == 2 and r['id'] == 257)
                        expect(entry['resident'], 1, label + ' resource became resident')
                    elif label == '65536-wraps-to-zero-noop':
                        assert_resource_status(state, RESOURCE_STATUS['zero_id'], label)
                        expect(state['status'], RETURN, label + ' source ID cast')
                    else:
                        assert_resource_status(state, RESOURCE_STATUS['source_load_invalid_index'], label)
                        expect((state['status'], state['fault']), (FAULT, 8), label + ' rejected resolved ID')
                    receipt['cases'].append({'case': label, 'mask': mask, 'resolved_id': value,
                                             'passed': True})


def test_child_alias_and_resets(binary: Path, receipt: dict[str, Any]) -> None:
    root = bytes.fromhex('420200')
    child = bytes.fromhex('0c025100')
    for mask in range(4):
        with tempfile.TemporaryDirectory(prefix='scumm-resource-alias-') as temp:
            case = Path(temp)
            catalog = make_catalog(case, root, child_code=child)
            with QMP(binary, 2, root, 10, full_catalog=catalog) as q:
                q.set('scumm-observation-mask', mask)
                q.set('scumm-observation-capacity', 256)
                initial_ctx = json.loads(q.get('scumm-full-resource-context-json'))
                initial_resource_epoch = initial_ctx['state']['reset_epoch']
                q.set('scumm-full-pass', True)
                state = q.run()
                assert_resource_status(state, RESOURCE_STATUS['already_resident'], 'child sees startup residency for its own script resource')
                ctx = json.loads(q.get('scumm-full-resource-context-json'))
                root_entry = next(r for r in ctx['state']['resources'] if r['kind'] == 2 and r['id'] == 1)
                child_entry = next(r for r in ctx['state']['resources'] if r['kind'] == 2 and r['id'] == 2)
                expect((root_entry['resident'], child_entry['resident']), (1, 1), 'root/child alias residency sync')
                full_resources = json.loads(q.get('scumm-full-resources-json'))['resources']
                child_view = next(r for r in full_resources if r['id'] == 2)
                expect(child_view['resident'], True, 'executable child residency mirrors resource state')
                if mask & 2:
                    state, wrapper, snap, composed = context_packet(q, root, catalog, child)
                    target = [w['change'] for w in composed['witnesses'] if w.get('channel') == 1 and
                              w['change'].get('domain') == 'resource' and
                              w['change'].get('field') == 4 and w['change'].get('subject') == 2]
                    expect(len(target), 1, 'child alias resource event emitted')
                    expect(target[0]['source_sha256'], digest(child), 'child alias event carries raw resource SHA')
                q.set('scumm-restart', True)
                reset_ctx = json.loads(q.get('scumm-full-resource-context-json'))['state']
                expect((reset_ctx['reset_epoch'], next(r['resident'] for r in reset_ctx['resources']
                       if r['kind'] == 2 and r['id'] == 1), next(r['resident'] for r in reset_ctx['resources']
                       if r['kind'] == 2 and r['id'] == 2)), (initial_resource_epoch + 1, 1, 0), 'software restart restores resource initial state')
                q.set('scumm-full-pass', True)
                q.run()
                system_reset = q.reset()
                expect((system_reset['pc'], system_reset['retired']), (0, 0), 'system reset CPU checkpoint')
                post_system = json.loads(q.get('scumm-full-resource-context-json'))['state']
                expect((post_system['reset_epoch'], next(r['resident'] for r in post_system['resources']
                       if r['kind'] == 2 and r['id'] == 2)), (initial_resource_epoch + 2, 0), 'system reset restores resource initial state')
                receipt['cases'].append({'case': 'root-child-alias-and-reset', 'mask': mask,
                                         'passed': True})


def test_sparse_child_atomicity(binary: Path, receipt: dict[str, Any]) -> None:
    child = bytes.fromhex('00')
    for op, label in ((0x42, 'start'), (0x4A, 'chain')):
        code = bytes((op, 2, 0))
        for mask in range(4):
            with tempfile.TemporaryDirectory(prefix='scumm-resource-unaliased-child-') as temp:
                case = Path(temp)
                catalog = make_catalog(case, code, child_code=child, alias_child=False)
                with QMP(binary, 2, code, 10, full_catalog=catalog) as q:
                    q.set('scumm-observation-mask', mask)
                    q.set('scumm-observation-capacity', 128)
                    before = json.loads(q.get('scumm-full-scheduler-json'))
                    q.set('scumm-full-pass', True)
                    state = q.run()
                    assert_resource_status(state, RESOURCE_STATUS['context_missing'], label + ' missing alias')
                    expect((state['status'], state['pc'], state['retired']), (BLOCKED, 0, 0), label + ' atomic block')
                    after = json.loads(q.get('scumm-full-scheduler-json'))
                    expect(after['slots'], before['slots'], label + ' allocates no slot')
                    expect(after['cycle'], before['cycle'] + 1, label + ' begins one bounded pass')
                    expect(after['control_generation'], before['control_generation'],
                           label + ' pass start does not alter control generation')
                    stopped_state = json.loads(q.get('scumm-full-state-json'))
                    stopped_context = json.loads(q.get('scumm-full-resource-context-json'))
                    stopped_resources = q.get('scumm-full-resources-json')
                    stopped_scheduler = q.get('scumm-full-scheduler-json')
                    stopped_events = q.get('scumm-events3-json')
                    for retry in range(2):
                        q.run()
                        expect(json.loads(q.get('scumm-full-state-json')), stopped_state,
                               label + ' repeated cont preserves state')
                        expect(json.loads(q.get('scumm-full-resource-context-json')), stopped_context,
                               label + ' repeated cont preserves canonical resource snapshot')
                        expect(q.get('scumm-full-resources-json'), stopped_resources,
                               label + ' repeated cont preserves executable resource snapshot')
                        expect(q.get('scumm-full-scheduler-json'), stopped_scheduler,
                               label + ' repeated cont preserves slot and source PCs')
                        expect(q.get('scumm-events3-json'), stopped_events,
                               label + ' repeated cont adds no observer completion')
                    receipt['cases'].append({'case': 'sparse-child-' + label, 'mask': mask,
                                             'passed': True})


def test_malformed_alias_rejected(binary: Path, receipt: dict[str, Any]) -> None:
    code = bytes.fromhex('00')
    with tempfile.TemporaryDirectory(prefix='scumm-resource-stale-') as temp:
        catalog = make_catalog(Path(temp), code, corrupt_root_body=True)
        q = QMP(binary, 2, code, 10, full_catalog=catalog)
        try:
            with q:
                raise CheckFailure('stale root resource body hash was admitted')
        except CheckFailure as exc:
            if 'deadline' in str(exc) or 'SCUMM_FULL:' not in str(exc):
                raise
            expect(q.process.returncode if q.process else None, 1,
                   'stale root resource body hash clean startup exit')
        else:
            raise CheckFailure('stale root resource body hash was admitted')
        receipt['cases'].append({'case': 'stale-root-alias-rejected', 'passed': True})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--qemu', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--only', choices=('all', 'no-context', 'direct', 'bounds',
        'source-metadata', 'full-width', 'alias-reset', 'sparse-start-chain', 'malformed'), default='all',
        help='run one independently bounded section; receipts record the selected scope')
    args = parser.parse_args()
    receipt: dict[str, Any] = {'schema': 'fdisbull-scumm-resource-native-fixture-1',
        'binary_sha256': digest(args.qemu.read_bytes()), 'scope': args.only, 'cases': []}
    sections = {
        'no-context': test_noops_without_context,
        'source-metadata': test_source_metadata,
        'direct': lambda b, r: test_direct_matrix(b, args.output.parent, r),
        'bounds': test_bounds_and_sparse,
        'full-width': test_full_width_variable_ids,
        'alias-reset': test_child_alias_and_resets,
        'sparse-start-chain': test_sparse_child_atomicity,
        'malformed': test_malformed_alias_rejected,
    }
    if args.only == 'all':
        for section in ('no-context', 'source-metadata', 'direct', 'bounds', 'full-width',
                        'alias-reset', 'sparse-start-chain', 'malformed'):
            sections[section](args.qemu, receipt)
    else:
        sections[args.only](args.qemu, receipt)
    expect(digest(args.qemu.read_bytes()), receipt['binary_sha256'], 'binary identity retained')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x') as stream:
        json.dump(receipt, stream, indent=2)
        stream.write('\n')
    print(f"resource native cases passed: {len(receipt['cases'])}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
