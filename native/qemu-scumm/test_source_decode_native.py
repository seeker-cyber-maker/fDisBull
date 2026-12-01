#!/usr/bin/env python3
"""Authored stopped-source selection and bit-variable TCG checks."""
import argparse
import json
import tempfile
from pathlib import Path
from test_native import QMP, expect, RETURN
from test_room_native import authored_room, fixture, sha


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--qemu', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    bit_program = bytes.fromhex('1b10000f01311410000f1a150f001a160000db1000151600')
    for version in (1, 2):
        for mask in range(4):
            with QMP(args.qemu, version, bit_program, 10) as machine:
                machine.set('scumm-observation-mask', mask)
                result = machine.run()
                expect((result['status'], result['retired'], result['vars'][1], result['vars'][20]),
                       (RETURN, 6, 0, 1), 'bit operations across masks')
                expect(result['eligible'], [6 if mask & 1 else 0, 0], 'bit observation channels')
    edge_cases = (
        ('420000', ['fallthrough']),
        ('c21400', ['call', 'assumed_return']),
        ('4a0200', ['replace_context']),
        ('620000', []),
        ('620200', ['conditional_continue']),
        ('720300', ['room_transition', 'assumed_return_if_context_survives']),
        ('8000', ['resume']),
    )
    for encoded, kinds in edge_cases:
        with QMP(args.qemu, 2, bytes.fromhex(encoded), 10) as machine:
            record = json.loads(machine.get('scumm-source-decode-json'))['records'][0]
            expect([edge['kind'] for edge in record['successors']], kinds, encoded)
            if encoded == 'c21400':
                expect(record['successors'][0]['target_id'], None, 'dynamic call target')
    # The same variable selector has a valid short frame at EOF and a
    # truncated long frame. Values are resolved in full, not narrowed.
    for value, expected_status, expected_fault in ((252, 6, 0), (508, 5, 2)):
        program = bytes.fromhex('1a14') + value.to_bytes(2, 'little') + bytes.fromhex('9914')
        with QMP(args.qemu, 2, program, 10) as machine:
            machine.set('scumm-source-pc', 4)
            decoded = json.loads(machine.get('scumm-source-decode-json'))
            record = decoded['records'][0]
            expect((decoded['stop'], record['framing'], record['handler']),
                   ('context_required', 'value_dependent', 'o2_doSentence'), 'dynamic frame identity')
            expect([(alt['condition'], alt['fault']) for alt in record['frame_alternatives']],
                   [('selector_is_fc_or_fb', 0), ('selector_other', 2)], 'conditional truncated extent')
            machine.set('scumm-step-budget', 1)
            machine.run()
            machine.set('scumm-step-budget', 10)
            stopped = machine.run()
            expect((stopped['status'], stopped['fault'], stopped['pc'], stopped['retired']),
                   (expected_status, expected_fault, 4, 1), 'full-value dynamic selection')
    root = bytes.fromhex('420218faff')
    child = bytes.fromhex('2801faff00')
    room_entry = bytes.fromhex('1a14010000')
    with tempfile.TemporaryDirectory(prefix='source-decode-') as directory:
        manifest = fixture(Path(directory), {1: root, 2: child, 5: b'\0'},
                           {3: authored_room(room_entry)})
        with QMP(args.qemu, 2, root, 10, resource_manifest=manifest,
                 root_slot=True, multi_global=True, room_transitions=True) as machine:
            before = machine.state()
            machine.set('scumm-source-kind', 1)
            machine.set('scumm-source-id', 2)
            global_view = json.loads(machine.get('scumm-source-decode-json'))
            expect(global_view['source']['code_sha256'], sha(child), 'selected global hash')
            expect(global_view['records'][0]['effect_domains'], ['control'], 'branch domain')
            expect(global_view['records'][0]['successors'],
                   [{'kind': 'true', 'pc': 4, 'in_range': True},
                    {'kind': 'false', 'pc': -2, 'in_range': False}], 'conditional successors')
            machine.set('scumm-source-kind', 2)
            machine.set('scumm-source-id', 3)
            room_view = json.loads(machine.get('scumm-source-decode-json'))
            expect(room_view['records'][0]['effect_domains'], ['variable'], 'room entry domain')
            expect((room_view['source']['body_offset'], room_view['source']['code_sha256']),
                   (29, sha(room_entry)), 'selected room body')
            expect(machine.state(), before, 'selection preserves stopped CPU and observation')
            machine.set('scumm-source-kind', 0)
            active = json.loads(machine.get('scumm-source-decode-json'))
            expect(active['records'][0]['successors'],
                   [{'kind': 'call', 'pc': None, 'in_range': None, 'target_kind': 'global_script',
                    'target_id': 2, 'operand': [0, 2, 1]},
                    {'kind': 'assumed_return', 'pc': 2, 'in_range': True}], 'call successors')
    args.output.write_text(json.dumps({'passed': True, 'cases': ['bit_masks_v1_v2', 'source_binding', 'successors', 'stopped_purity']}) + '\n')


if __name__ == '__main__':
    main()
