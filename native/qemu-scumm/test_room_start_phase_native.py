#!/usr/bin/env python3
"""Bounded authored native acceptance for the LOADROOM START stop."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import tempfile

from events3_composition import SceneInputError
from room_start_scene_composition import compose_start
from start_phase_fixture import build, capture
from test_native import QMP, expect, sha256_file


def packet(q, name):
    return json.loads(q.get(name))


def check_tampering(before, after, continuation, journal, code, raw):
    def reject(**override):
        args = dict(before=before, after=after, continuation=continuation,
                    journal=journal, code=code, catalog_bytes=raw)
        args.update(override)
        try:
            compose_start(**args)
        except SceneInputError:
            return
        raise AssertionError('tampered START evidence accepted')
    false_id = deepcopy(continuation)
    false_id['operation']['id'] += 1
    reject(continuation=false_id)
    false_checkpoint = deepcopy(continuation)
    false_checkpoint['checkpoint']['control_generation'] += 1
    reject(continuation=false_checkpoint)
    false_owner = deepcopy(after)
    false_owner['dialog']['message']['have_msg'] = 17
    reject(after=false_owner)
    false_source = deepcopy(journal)
    row = next(r for r in false_source['records'] if r['phase'] == 3)
    row['transition']['id'] += 1
    reject(journal=false_source)


def variant_cases(base, binary):
    results = []
    for mode in ('direct', 'variable'):
        for name in ('missing_room', 'missing_dialog', 'zero_do_effect'):
            folder = base / (mode + '-' + name)
            folder.mkdir()
            path, code = build(folder, mode)
            catalog = json.loads(path.read_text())
            if name == 'missing_room':
                del catalog['room_context']
            elif name == 'missing_dialog':
                del catalog['dialog_context']
            else:
                catalog['room_context']['do_effect'] = 0
            path.write_text(json.dumps(catalog, sort_keys=True) + '\n')
            raw = path.read_bytes()
            with QMP(binary, 2, code, 30, full_catalog=path) as q:
                q.set('scumm-observation-mask', 2)
                q.set('scumm-observation-capacity', 128)
                actors_before = packet(q, 'scumm-full-actors-json')
                resources_before = packet(q, 'scumm-full-resources-json')
                if name == 'zero_do_effect':
                    before = capture(q, raw, code)
                else:
                    owner = 'scumm-full-dialog-json' if name == 'missing_room' else 'scumm-full-room-owned-json'
                    before = packet(q, owner)
                q.set('scumm-full-pass', True)
                q.run()
                state = packet(q, 'scumm-full-state-json')
                continuation = packet(q, 'scumm-full-room-continuation-json')
                journal = packet(q, 'scumm-events3-json')
                expect(packet(q, 'scumm-full-actors-json')['actors'],
                       actors_before['actors'], 'variant actor table unchanged')
                expect(packet(q, 'scumm-full-resources-json')['resources'],
                       resources_before['resources'], 'variant resources unchanged')
                if name == 'zero_do_effect':
                    after = capture(q, raw, code)
                    result = compose_start(before=before, after=after,
                                           continuation=continuation, journal=journal,
                                           code=code, catalog_bytes=raw)
                    expect(result['changed_fields'][-2:], [('room', 7), ('room', 8)],
                           'changed-only effect omission')
                    expect(len(result['changed_fields']), 6, 'six remaining START changes')
                    expect(result['history_complete'], True, 'variant complete history')
                else:
                    after = packet(q, owner)
                    if name == 'missing_room':
                        expect((after['message'], after['ui']),
                               (before['message'], before['ui']),
                               'missing room left dialog owner unchanged')
                    else:
                        expect((after['state'], after['room_owned_generation']),
                               (before['state'], before['room_owned_generation']),
                               'missing dialog left room owner unchanged')
                    expect(continuation['active'], False, 'missing owner refuses START')
                    expect(journal['eligible'], [0, 0], 'missing owner has no START event')
                expect((state['status'], state.get('blocked_reason')),
                       (6, 'room_transition_required'), 'variant blocked terminal')
                results.append({'mode': mode, 'variant': name,
                                'continuation': continuation['active'],
                                'eligible': journal['eligible']})
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--qemu', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    cases = []
    with tempfile.TemporaryDirectory(prefix='scumm-start-', dir=args.output.parent) as temp:
        base = Path(temp)
        for mode in ('direct', 'variable'):
            folder = base / mode
            folder.mkdir()
            path, code = build(folder, mode)
            raw = path.read_bytes()
            for mask in range(4):
                for capacity in (0, 3, 128):
                    with QMP(args.qemu, 2, code, 30, full_catalog=path) as q:
                        q.set('scumm-observation-mask', mask)
                        q.set('scumm-observation-capacity', capacity)
                        initial = capture(q, raw, code)
                        q.set('scumm-full-pass', True)
                        q.run()
                        final = capture(q, raw, code)
                        journal = packet(q, 'scumm-events3-json')
                        continuation = packet(q, 'scumm-full-room-continuation-json')
                        try:
                            result = compose_start(before=initial, after=final,
                                                   continuation=continuation, journal=journal,
                                                   code=code, catalog_bytes=raw)
                        except SceneInputError as exc:
                            rows = [(r['pc'], r['next_pc'], r['retired'], r.get('bytes'))
                                    for r in journal['records'] if r['phase'] == 3]
                            raise AssertionError(f'{mode=} {mask=} {capacity=} {rows=}') from exc
                        expect(result['history_complete'], bool(mask & 2 and capacity >= 8),
                               'complete START observation')
                        expect(len(result['changed_fields']), 7, 'changed-only START semantics')
                        expect(journal['stored'][1], min(7, max(0, capacity - (1 if mode == 'variable' and mask & 1 else 0))) if mask & 2 else 0,
                               'START scene capacity')
                        error = q.set('scumm-full-pass', True, error=True)
                        expect(error['class'], 'GenericError', 'blocked parent refuses second pass')
                        expect(packet(q, 'scumm-full-room-continuation-json'), continuation,
                               'failed pass did not advance continuation')
                        if mask == 3 and capacity == 128:
                            check_tampering(initial, final, continuation, journal, code, raw)
                            for reset_kind in ('software', 'system'):
                                if reset_kind == 'software':
                                    q.set('scumm-restart', True)
                                else:
                                    q.reset()
                                reset_cont = packet(q, 'scumm-full-room-continuation-json')
                                expect(reset_cont['active'], False, 'reset clears continuation')
                                q.set('scumm-observation-mask', mask)
                                q.set('scumm-observation-capacity', capacity)
                                reset_initial = capture(q, raw, code)
                                q.set('scumm-full-pass', True)
                                q.run()
                                replay = capture(q, raw, code)
                                replay_journal = packet(q, 'scumm-events3-json')
                                replay_cont = packet(q, 'scumm-full-room-continuation-json')
                                replay_result = compose_start(before=reset_initial, after=replay,
                                                              continuation=replay_cont,
                                                              journal=replay_journal, code=code,
                                                              catalog_bytes=raw)
                                expect(replay_result['history_complete'], True,
                                       'reset replay complete history')
                                expect(replay_cont['operation']['id'] > continuation['operation']['id'],
                                       True, 'continuation ID monotonic after reset')
                                continuation = replay_cont
                        cases.append(dict(mode=mode, mask=mask, capacity=capacity,
                                          eligible=journal['eligible'], stored=journal['stored'],
                                          dropped=journal['dropped'], exhausted=journal['exhausted'],
                                          history_complete=result['history_complete'],
                                          state=result['state']))
        variants = variant_cases(base, args.qemu)
    receipt = {'schema': 'fdisbull-scumm-room-start-native-1',
               'qemu_sha256': sha256_file(args.qemu),
               'case_count': len(cases), 'cases': cases, 'variant_cases': variants,
               'qualification': 'authored START stop only; no child, EXIT, display or original-game claim'}
    args.output.write_text(json.dumps(receipt, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'case_count': len(cases), 'variant_case_count': len(variants),
                      'qemu_sha256': receipt['qemu_sha256'],
                      'complete': sum(c['history_complete'] for c in cases),
                      'lost': sum(bool(c['dropped'][1]) for c in cases),
                      'output': str(args.output)}))


if __name__ == '__main__':
    main()
