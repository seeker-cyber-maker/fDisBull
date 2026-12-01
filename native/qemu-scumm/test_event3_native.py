#!/usr/bin/env python3
"""Bounded authored tests for the partial opt-in events-3 observer."""
import argparse
import json
import tempfile
from pathlib import Path
from test_native import QMP, expect, RETURN
from test_multiglobal_native import bank
from test_runtime_native import fixture
from test_room_objects_native import open_fixture, sha


def journal(machine):
    return json.loads(machine.get('scumm-events3-json'))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--qemu', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    code = bytes.fromhex('1a1401000102050600')
    baseline = None
    for mask in range(4):
        with QMP(args.qemu, 2, code, 10) as machine:
            machine.set('scumm-events3-enabled', True)
            machine.set('scumm-observation-mask', mask)
            result = machine.run()
            state = {key: result[key] for key in ('pc', 'status', 'retired', 'vars')}
            if baseline is None:
                baseline = state
            else:
                expect(state, baseline, 'events-3 mask invariance')
            expect((result['status'], result['retired']), (RETURN, 3), 'retirement')
            events = journal(machine)
            expect(events['coverage'], 'partial', 'coverage qualification')
            expect(events['eligible'], [3 if mask & 1 else 0, 3 if mask & 2 else 0],
                   'sparse typed changes')
            if mask == 3:
                expect([item['channel'] for item in events['records']], [0, 0, 1, 1, 1, 0],
                       'disasm precedes associated scene changes')
                expect([item['change']['field'] for item in events['records'] if item['channel']],
                       [1, 2, 10], 'actor position and binding fields')
            previous_epoch = events['epoch']
            machine.set('scumm-observation-clear', True)
            expect((journal(machine)['count'], journal(machine)['epoch']), (0, previous_epoch + 1), 'clear')
    with QMP(args.qemu, 2, bytes.fromhex('461480461400'), 10) as machine:
        machine.set('scumm-restart', True)
        legacy_epoch = machine.state()['epoch']
        machine.set('scumm-events3-enabled', True)
        expect(journal(machine)['epoch'], legacy_epoch, 'late enable epoch alignment')
        machine.set('scumm-observation-mask', 3)
        machine.run()
        captured = journal(machine)
        assert captured['count'] > 0
        machine.set('scumm-observation-mask', 0)
        machine.run()
        retained = journal(machine)
        expect(retained['records'], captured['records'], 'mask change keeps prior records')
        expect(retained['mask'], 0, 'current mask is independent of retained history')
        machine.set('scumm-restart', True)
        expect((journal(machine)['epoch'], journal(machine)['count']),
               (machine.state()['epoch'], 0), 'restart clears both journals')
        machine.command('system_reset')
        expect((journal(machine)['epoch'], journal(machine)['count']),
               (machine.state()['epoch'], 0), 'system reset clears both journals')
    with QMP(args.qemu, 2, bytes.fromhex('461480461480461400'), 10) as machine:
        machine.set('scumm-events3-enabled', True)
        machine.set('scumm-observation-mask', 3)
        machine.run()
        first = journal(machine)['records']
        machine.set('scumm-events3-enabled', False)
        machine.run()
        expect(journal(machine)['records'], first, 'disabled journal retains history without backfill')
        machine.set('scumm-events3-enabled', True)
        machine.run()
        final = journal(machine)['records']
        expect(final[:len(first)], first, 'reenable retains old provenance')
        assert len(final) > len(first)
        assert final[-1]['generation'] > first[-1]['generation']
    with QMP(args.qemu, 2, bytes.fromhex('0102050600'), 10) as machine:
        machine.set('scumm-events3-enabled', True)
        machine.set('scumm-observation-mask', 3)
        machine.set('scumm-observation-capacity', 1)
        machine.run()
        limited = journal(machine)
        expect((limited['eligible'], limited['stored'], limited['dropped']),
               ([2, 3], [1, 0], [1, 3]), 'ordered channel loss')
        first = limited['records'][0]
        expect((first['selected_mask'], first['scene_total'], first['scene_staged'],
                first['scene_stored'], first['scene_truncated']), (3, 3, 3, 0, True),
               'per-transaction loss qualification')
    root_only = bytes.fromhex('8000')
    with tempfile.TemporaryDirectory(prefix='event3-root-') as directory:
        manifest = fixture(Path(directory), root_only)
        with QMP(args.qemu, 2, root_only, 10, resource_manifest=manifest, root_slot=True) as machine:
            machine.set('scumm-events3-enabled', True)
            machine.set('scumm-observation-mask', 3)
            machine.set('scumm-root-pass', True)
            machine.run()
            machine.set('scumm-root-pass', True)
            machine.run()
            rows = journal(machine)['records']
            stopped = [row for row in rows if row['channel'] == 1 and
                       row['change']['domain'] == 'slot' and row['change']['field'] == 1]
            expect((stopped[-1]['change']['subject'], stopped[-1]['change']['after']),
                   (1, 3), 'single-root terminal slot lifecycle')
    root = bytes.fromhex('4202461400')
    child = bytes.fromhex('8000')
    with tempfile.TemporaryDirectory(prefix='event3-bank-') as directory:
        manifest = bank(Path(directory), {1: root, 2: child})
        with QMP(args.qemu, 2, root, 10, resource_manifest=manifest,
                 root_slot=True, multi_global=True) as machine:
            machine.set('scumm-events3-enabled', True)
            machine.set('scumm-observation-mask', 3)
            machine.set('scumm-root-pass', True)
            machine.run()
            events = journal(machine)['records']
            call = next(row for row in events if row['channel'] == 0 and row['opcode'] == 0x42)
            expect((call['source']['id'], call['transfer']['active_id'],
                    call['transfer']['caller_id'], call['transfer']['caller_pc']),
                   (1, 2, 1, 2), 'actual child and saved caller')
            yielded = next(row for row in events if row['channel'] == 0 and
                           row['source']['id'] == 2 and row['opcode'] == 0x80)
            expect((yielded['next_pc'], yielded['transfer']['active_id'],
                    yielded['transfer']['active_pc']), (1, 1, 2),
                   'yield continuation distinct from restored caller')
            assert any(row['channel'] == 1 and row['change']['domain'] == 'slot' for row in events)
    with tempfile.TemporaryDirectory(prefix='event3-restart-') as directory:
        manifest = bank(Path(directory), {1: bytes.fromhex('420200'), 2: bytes.fromhex('420200')})
        with QMP(args.qemu, 2, bytes.fromhex('420200'), 10, resource_manifest=manifest,
                 root_slot=True, multi_global=True) as machine:
            machine.set('scumm-events3-enabled', True)
            machine.set('scumm-observation-mask', 3)
            machine.set('scumm-step-budget', 2)
            machine.set('scumm-root-pass', True)
            machine.run()
            restart = next(row for row in journal(machine)['records'] if row['channel'] == 0 and
                           row['source']['id'] == 2 and row['opcode'] == 0x42)
            expect((restart['transfer']['has_caller'], restart['transfer']['caller_id'],
                    restart['transfer']['caller_pc']), (True, 1, 2),
                   'nearest valid ancestor survives stale self-restart frame')
    with tempfile.TemporaryDirectory(prefix='event3-room-') as directory:
        code, room, manifest, receipt, machine = open_fixture(args.qemu, Path(directory))
        with machine:
            machine.set('scumm-events3-enabled', True)
            machine.set('scumm-observation-mask', 3)
            machine.set('scumm-root-pass', True)
            machine.run()
            rows = journal(machine)['records']
            scene_rows = [row for row in rows if row['channel'] == 1]
            objects = [row['change'] for row in scene_rows if row['change']['domain'] == 'object']
            assert objects and all(row['source_id'] == 3 and row['source_sha256'] == sha(room) for row in objects)
            assert any(row['field'] == 3 and row['after'] == 1 for row in objects)
            assert any(row['domain'] == 'room' and row['field'] == 1 and row['after'] == 3
                       for row in (item['change'] for item in scene_rows))
            assert any(row['domain'] == 'resource' and row['source_sha256']
                       for row in (item['change'] for item in scene_rows))
    args.output.write_text(json.dumps({'passed': True, 'scope': 'partial events-3'}) + '\n')


if __name__ == '__main__':
    main()
