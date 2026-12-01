#!/usr/bin/env python3
"""Authored v0/v1 resource-operation QMP cases, separate from the v2 fixture."""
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
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_native import QMP, expect  # noqa: E402
from events3_composition import load_full_view, compose_events3  # noqa: E402
from resource_context_composition import bind_resource_context  # noqa: E402

KINDS = {'costume': (0, 2), 'room': (1, 3), 'script': (2, 5), 'sound': (3, 6)}
OPERATIONS = ('load', 'lock', 'unlock')
MASKS = range(4)
V0_OPCODES = {
    'costume': {'load': 0x30, 'lock': 0x13, 'unlock': 0x93},
    'room': {'load': 0x4A, 'lock': 0x4D, 'unlock': 0xCD},
    'script': {'load': 0x4C, 'lock': 0x33, 'unlock': 0xB3},
    'sound': {'load': 0x0C, 'lock': 0x53, 'unlock': 0xD3},
}
STATUS_OK = 0
RETURN = 3


def digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def catalog_for(base: Path, version: int, code: bytes, kind: str, operation: str,
                ident: int = 3) -> Path:
    scumm_type = KINDS[kind][0]
    data = bytes((0x90 + scumm_type, 0x35, 0x6B))
    name = f'{kind}-{ident}.bin'
    (base / name).write_bytes(data)
    row = {'id': ident, 'backing': 'available', 'size': len(data),
           'sha256': digest(data), 'path': name,
           'initial_resident': operation == 'unlock',
           'initial_locked': operation == 'unlock'}
    tables = {}
    for table_name, (table_type, _) in KINDS.items():
        tables[table_name] = {
            'count': 32, 'bounds_known': True, 'entries_complete': False,
            'rows': [row] if table_name == kind else [],
        }
    context = {'schema': 'fdisbull-scumm-full-resources-1', 'game': 'other',
               'tables': tables, 'script_aliases': []}
    catalog = {'schema': 'fdisbull-scumm-full-catalog-1', 'version': version,
        'dialect': 'classic', 'code_size': len(code), 'code_sha256': digest(code),
        'variable_count': 256, 'cutscene_exit_key': -1, 'game_hooks': 'none',
        'resources': [], 'resource_context': context}
    path = base / 'catalog.json'
    path.write_text(json.dumps(catalog, sort_keys=True) + '\n')
    return path


def assert_observer(q: QMP, code: bytes, catalog: Path, expected_field: int,
                    expected_subject: int, source_hash: str) -> None:
    encoded = catalog.read_bytes()
    state = json.loads(q.get('scumm-full-state-json'))
    bank = load_full_view(code, encoded, state)
    wrapper = json.loads(q.get('scumm-full-resource-context-json'))
    bank, _snapshot = bind_resource_context(catalog_bytes=encoded, state=state,
                                             wrapper=wrapper, bank=bank)
    composed = compose_events3(bank=bank,
        journal=json.loads(q.get('scumm-events3-json')), scene=state)
    changes = [w['change'] for w in composed['witnesses']
               if w.get('channel') == 1 and w.get('change', {}).get('domain') == 'resource']
    target = [c for c in changes if c.get('field') == expected_field and
              c.get('subject') == expected_subject]
    expect(len(target), 1, 'typed resource observer change')
    expect(target[0].get('source_sha256'), source_hash, 'observer source hash')


def one_case(binary: Path, version: int, kind: str, operation: str,
             mask: int, receipt: dict[str, Any]) -> None:
    ident = 3
    if version == 0:
        first = V0_OPCODES[kind][operation]
        code = bytes((first, ident, 0x05))  # v0 stopCurrentScript.
        selector = None
    else:
        selector = (KINDS[kind][1] << 4) | {'load': 1, 'lock': 3, 'unlock': 2}[operation]
        code = bytes((0x0C, ident, selector, 0x00))
    with tempfile.TemporaryDirectory(prefix=f'scumm-resource-v{version}-') as temp:
        base = Path(temp)
        catalog = catalog_for(base, version, code, kind, operation, ident)
        with QMP(binary, version, code, 10, full_catalog=catalog) as q:
            q.set('scumm-observation-mask', mask)
            q.set('scumm-observation-capacity', 128)
            state = q.run()
            expect(state['resource_status'], STATUS_OK,
                   f'v{version} {kind} {operation} status')
            expect((state['status'], state['pc'], state['retired']),
                   (RETURN, len(code), 2), f'v{version} {kind} {operation} retirement')
            if mask & 2:
                scumm_type = KINDS[kind][0]
                expected_field = 5 if operation == 'load' else 6
                if mask & 2:
                    wrapper = json.loads(q.get('scumm-full-resource-context-json'))
                    source_row = next(r for r in wrapper['state']['resources']
                                      if r['scumm_type'] == scumm_type and r['id'] == ident)
                    assert_observer(q, code, catalog, expected_field,
                                    (scumm_type << 16) | ident, source_row['sha256'])
            wrapper = json.loads(q.get('scumm-full-resource-context-json'))
            entry = next(r for r in wrapper['state']['resources']
                         if r['scumm_type'] == KINDS[kind][0] and r['id'] == ident)
            expect((entry['resident'], entry['locked']),
                   (1, 1 if operation == 'lock' else 0) if operation == 'load' else
                   ((0, True) if operation == 'lock' else (1, False)),
                   f'v{version} {kind} {operation} logical state')
    receipt['cases'].append({'version': version, 'kind': kind,
        'operation': operation, 'mask': mask,
        'opcode': first if version == 0 else 0x0C,
        'selector': selector, 'passed': True})


def test_source_metadata(binary: Path, version: int, receipt: dict[str, Any]) -> None:
    # A zero-ID load is a source-defined no-op: static source metadata must not
    # advertise a resource mutation.
    noop = bytes((0x0C, 0, 0x05)) if version == 0 else bytes((0x0C, 0, 0x51, 0x00))
    with tempfile.TemporaryDirectory(prefix=f'scumm-resource-v{version}-metadata-') as temp:
        base = Path(temp)
        catalog = catalog_for(base, version, noop, 'script', 'load', ident=3)
        with QMP(binary, version, noop, 10, full_catalog=catalog) as q:
            document = json.loads(q.get('scumm-full-source-decode-json'))
            record = document['records'][0]
            expect(record['effect_domains'], ['none'],
                   f'v{version} zero-ID no-op source domains')
            expect(record['effect_access'], 'none',
                   f'v{version} zero-ID no-op source access')
            expect(record['subject_operand'], None,
                   f'v{version} zero-ID no-op source subject')
            receipt['cases'].append({'version': version, 'case': 'zero-id-noop',
                'effect_domains': ['none'], 'effect_access': 'none',
                'subject_operand': None, 'passed': True})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--qemu', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    receipt: dict[str, Any] = {'schema': 'fdisbull-scumm-v0-v1-resource-native-1',
        'binary_sha256': digest(args.qemu.read_bytes()), 'cases': []}
    for version in (0, 1):
        test_source_metadata(args.qemu, version, receipt)
        for kind in KINDS:
            for operation in OPERATIONS:
                for mask in MASKS:
                    one_case(args.qemu, version, kind, operation, mask, receipt)
    expect(digest(args.qemu.read_bytes()), receipt['binary_sha256'], 'immutable binary identity')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x') as stream:
        json.dump(receipt, stream, indent=2)
        stream.write('\n')
    print(f"v0/v1 resource native cases passed: {len(receipt['cases'])}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
