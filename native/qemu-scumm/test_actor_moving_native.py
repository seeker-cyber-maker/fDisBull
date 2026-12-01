#!/usr/bin/env python3
"""Independent moving hide/old-stand/assign/show CPU and scene experiment.

Only the native CPU parses and executes bytecode. This driver checks source
order, two immutable asset identities, atomic faults and both reset paths.
SPDX-License-Identifier: GPL-2.0-or-later
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile

from actor_show_scale_composition import compose_actor_show_scale
from scene_composition import read_candidates
from test_actor_room_show_native import make_room_catalog, capture_room, logical as room_logical
from test_actor_visible_native import capture_visible, logical as visible_logical
from test_native import QMP, expect


SUCCESS = ('moving_room', 'moving_zero', 'moving_zero_invalid', 'offroom',
           'same_costume', 'zero_costume')
FAILURES = ('old_malformed_new_missing', 'old_assert_new_invalid', 'missing_old',
            'missing_new', 'new_malformed', 'walk_script_256')


def make_moving_catalog(base, version, name):
    path, _, new_raw = make_room_catalog(base, version,
        'malformed_third' if name == 'new_malformed' else
        'zero_costume' if name == 'zero_costume' else 'three_frames')
    cat = json.loads(path.read_bytes()); ctx = cat['actor_context']
    zero = name in ('moving_zero', 'moving_zero_invalid')
    prefix = bytes.fromhex('1a28ffff') if name == 'moving_zero_invalid' else b''
    operation = bytes.fromhex('53012804') if prefix else bytes((0x13, 1,
        0 if name == 'zero_costume' else 1 if name == 'same_costume' else
        255 if name == 'old_assert_new_invalid' else 2, 4))
    code = prefix + operation + b'\x00'; pc = len(prefix)
    cat['code_sha256'] = sha256(code).hexdigest(); cat['code_size'] = len(code)
    ctx['current_room'] = 0 if zero else 4
    ctx['actors'][1].update(room=0 if zero else 3 if name == 'offroom' else 4,
        moving=8, need_redraw=False)
    if zero:
        del ctx['geometry']
    if name == 'old_assert_new_invalid':
        ctx['animation_frames'][1]['stand_frame'] = 62
        ctx['animation'][1]['stand_frame'] = 62
    if name == 'walk_script_256':
        ctx['animation'][1]['walk_script'] = 256
    old = bytearray(new_raw)
    # The old stand selects command5, whereas the new stand selects command2.
    # A different command byte binds even non-decoding rows to a distinct hash.
    old[71 if version == 1 else 72] = 5; old[113] = 0x22
    if name == 'old_malformed_new_missing':
        old[41:43] = (128).to_bytes(2, 'little')
    old_raw = bytes(old); (base/'old-costume.bin').write_bytes(old_raw)
    rows = cat['resource_context']['tables']['costume']['rows']
    rows.insert(0, dict(id=1, backing='available', size=len(old_raw),
        sha256=sha256(old_raw).hexdigest(), path='old-costume.bin',
        initial_resident=False, initial_locked=False))
    if name == 'missing_old':
        rows[0]['backing'] = 'unavailable'; del rows[0]['path']
    if name in ('missing_new', 'old_malformed_new_missing'):
        rows[1]['backing'] = 'unavailable'; del rows[1]['path']
    path.write_text(json.dumps(cat, sort_keys=True)+'\n')
    return path, code, pc, old_raw, new_raw, zero


def capture(q, code, path, zero):
    if not zero:
        return capture_room(q, code, path)
    state, bank, packet = capture_visible(q, code, path)
    packet['scale'] = compose_actor_show_scale(catalog_bytes=path.read_bytes(),
        state=state, bank=bank, show_scale=json.loads(q.get('scumm-full-actor-show-scale-json')))
    return state, bank, packet


def logical(packet, zero):
    if not zero:
        return room_logical(packet)
    result = visible_logical(packet); result['scale'] = deepcopy(packet['scale']['actors'])
    return result


def check_effects(packet, version, name, pc, old_raw, new_raw, zero):
    rows = [r['change'] for r in packet['journal']['witnesses'] if r['channel'] == 1 and r['pc'] == pc]
    key = lambda r: (r['domain'], r['field'])
    for r in rows:
        if r['domain'] == 'actor':
            subject = r['subject'] >> 8 if r['field'] == 25 or 33 <= r['field'] <= 37 else r['subject']
            expect(subject, 1, 'every compound actor change targets actor1')
    expect([key(r) for r in rows[:2]], [('actor', 26), ('actor', 6)],
        'needs-init precedes hide movement stop')
    old_hash = sha256(old_raw).hexdigest(); new_hash = sha256(new_raw).hexdigest()
    loads = [r for r in rows if key(r) == ('resource', 5)]
    wanted = [1] if zero or name in ('same_costume', 'zero_costume') else [2] if name == 'offroom' else [1, 2]
    expect([r['subject'] for r in loads], wanted, 'canonical old/new loads occur once in source order')
    for r in loads:
        expect((r['before'], r['after']), (0, 1), 'implicit residency transition')
        expect(r['source_sha256'], old_hash if r['subject'] == 1 else new_hash, 'load uses its own immutable asset')
    old_channels = [r for r in rows if key(r) == ('actor', 34) and r['source_sha256'] == old_hash]
    new_channels = [r for r in rows if key(r) == ('actor', 34) and r['source_sha256'] == new_hash]
    if name == 'same_costume':
        expect([r['after'] for r in old_channels], [5, 5, 3, 4], 'same asset decodes before and after reset')
    else:
        expect([r['after'] for r in old_channels], [] if name == 'offroom' else [5], 'old stand decoded only in current room')
        expect([r['after'] for r in new_channels], [] if zero or name in ('offroom', 'zero_costume') else [2, 3, 4],
            'new show has distinct ordered channel sources')
    if name != 'offroom':
        keys = [key(r) for r in rows]
        ordered = [('actor', 31), ('actor', 15), ('actor', 27), ('resource', 5), ('actor', 34), ('actor', 32), ('actor', 7)]
        positions = [keys.index(k) for k in ordered]
        expect(positions, sorted(positions), 'old start progress/redraw/counter/load/decode/frame precedes hide')
        old_decode = next(i for i,r in enumerate(rows) if key(r) == ('actor',34) and r['source_sha256'] == old_hash)
        hide = next(i for i,r in enumerate(rows) if key(r) == ('actor',7) and r['after'] == 0)
        expect(old_decode < hide, True, 'old asset decoding completes before visibility clears')
    framebytes = [r['after'] for r in rows if key(r) == ('actor', 32)]
    expect(framebytes, [] if name == 'offroom' else [0] if zero or name == 'zero_costume' else [0, 1, 2],
        'old and new frame-byte assignments retain intermediates')
    moving = [(r['before'], r['after']) for r in rows if key(r) == ('actor', 6)]
    expect(moving, [(8, 0)] if zero else [(8, 0), (0, 4), (4, 0)], 'hide stop precedes adjustment turn and final stop')
    if version == 2:
        palettes = [i for i,r in enumerate(rows) if key(r) == ('actor',25)]
        last_boundary = max(i for i,r in enumerate(rows) if key(r) == ('actor', 7))
        expect(min(palettes) > last_boundary, True, 'palette reset follows complete hide/show')


def run_case(binary, version, mask, name):
    with tempfile.TemporaryDirectory(prefix='scumm-moving-native-') as tmp:
        base = Path(tmp); path, code, pc, old_raw, new_raw, zero = make_moving_catalog(base, version, name)
        with QMP(binary, version, code, 10, full_catalog=path) as q:
            q.set('scumm-observation-mask', mask); q.set('scumm-observation-capacity', 4096)
            _, bank, before = capture(q, code, path, zero); graph = read_candidates(q, bank)
            expect(q.state()['retired'], 0, 'native source parsing has no execution side effects')
            candidate = next(c for c in graph['scene_candidates'] if c['anchor']['pc'] == pc)
            expect(candidate['effect_domains'], ['actor', 'resource'], 'CPU-parsed assignment scene domains')
            expect(next(d for d in candidate['effect_details'] if d['condition']=='moving_old_costume'),
                dict(domain='resource', access='read_write', condition='moving_old_costume', target_operand=None),
                'CPU graph identifies the implicit old costume dependency')
            # Admission owns immutable bytes; backing-file changes cannot alter either asset.
            (base/'old-costume.bin').write_bytes(b'old backing overwritten')
            (base/'costume.bin').write_bytes(b'new backing overwritten')
            q.run(); state, _, after = capture(q, code, path, zero)
            expect(after['journal']['observation']['exhausted'], False, 'compound observer accepted all typed stages')
            expect(after['journal']['observation']['dropped'], [0, 0], 'no dropped compound observations')
            negative = name in FAILURES; prefix_retired = int(bool(pc))
            if negative:
                fault = 1 if name == 'old_assert_new_invalid' else 8
                pending = name in ('missing_old', 'missing_new', 'walk_script_256')
                expect((state['status'], state['fault'], state['pc'], state['retired']),
                    (6 if pending else 5, 0 if pending else fault, pc, prefix_retired),
                    'old failure takes precedence and assignment remains unretired')
                expect(logical(after, zero), logical(before, zero), 'failure restores both assets and every actor field')
                expect([r for r in after['journal']['witnesses'] if r['channel'] == 1], [], 'failed assignment publishes no scene changes')
            else:
                expect((state['status'], state['fault'], state['pc'], state['retired']),
                    (3, 0, len(code), prefix_retired+2), 'moving costume assignment retires once then stop')
                a = after['actors'][1]; c = after['costume'][1]
                costume = 65535 if name == 'moving_zero_invalid' else 0 if name == 'zero_costume' else 1 if name == 'same_costume' else 2
                expect((a['costume'], a['visible'], a['need_redraw'], a['moving']),
                    (costume, not zero, not zero, 0), 'moving assignment final actor state')
                expect((c['needs_init'], c['anim_counter'], c['sound_counter'], c['sound_pos'], c['stopped']),
                    (True, 0, 0, 0, 0), 'all source counters and initialization state')
                animated = not zero and name not in ('offroom', 'zero_costume')
                expect((c['anim_progress'], c['frame_byte']), (0, 2) if animated else (7, 5) if name == 'offroom' else (0, 0),
                    'old stand progress retained when new show does not animate')
                expect(c['frame'], [8]+[65535]*15 if animated else [65535]*16, 'final reset and decode channel frames')
                if animated:
                    expect((c['current'][0], c['start'][0], c['end'][0]), (4, 4, 4), 'third animation owns final channel')
                else:
                    expect(all(c[k] == [65535]*16 for k in ('current','start','end')), True, 'unanimated assigned costume has reset channels')
                expect(after['presentation']['actors'][1]['need_bg_reset'], True, 'hide records background reset intent')
                expect(after['palette'][256:272], list(range(16)) if version == 2 else [9]*16, 'versioned palette assignment')
                if zero:
                    expect(after['scale'], before['scale'], 'room-zero early return preserves scale')
                    expect((a['x'], a['y'], a['walkbox'], a['walk_dest_x']), (5, 15, 255, 22), 'room-zero early return skips geometry')
                else:
                    expect((a['x'],a['y'],a['walkbox'],a['walk_dest_box'],a['walk_dest_x']), (10,15,0,0,-1), 'show adjusts position through room bytes')
                    expect((after['scale']['actors'][1]['scale_y'], after['scale']['actors'][1]['scale_x']), (255,255), 'show applies scale override')
                resources = {r['id']: r for r in after['resources'] if r['scumm_type'] == 0}
                expect((resources[1]['resident'], resources[1]['locked']), (0 if name == 'offroom' else 1, 0), 'old asset residency')
                expect((resources[2]['resident'], resources[2]['locked']), (0 if zero or name in ('same_costume','zero_costume') else 1, 1), 'new asset residency and preserved lock')
                if mask & 2:
                    check_effects(after, version, name, pc, old_raw, new_raw, zero)
            expect(len([r for r in after['journal']['witnesses'] if r['channel'] == 0]),
                (prefix_retired if negative else prefix_retired+2) if mask & 1 else 0, 'DISASM exact retirement count')
            for reset in ('software', 'system'):
                if reset == 'software': q.set('scumm-restart', True)
                else: q.reset()
                _, _, restored = capture(q, code, path, zero)
                expect(logical(restored, zero), logical(before, zero), reset+' restores all state and both resource rows')
            return dict(case=name, version=version, dialect='classic', mask=mask, passed=True, executed=not negative,
                code_hex=code.hex(), code_sha256=sha256(code).hexdigest(), assignment_pc=pc,
                old_sha256=sha256(old_raw).hexdigest(), new_sha256=sha256(new_raw).hexdigest(),
                witnesses=after['journal']['witnesses'], logical=logical(after, zero))


def main():
    p = argparse.ArgumentParser(description=__doc__); p.add_argument('--qemu', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True); args = p.parse_args()
    if args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]): p.error('receipt must remain outside source')
    digest = sha256(args.qemu.read_bytes()).hexdigest(); results = []
    for version in (1, 2):
        for name in SUCCESS + FAILURES:
            baseline = None
            for mask in range(4):
                result = run_case(args.qemu, version, mask, name)
                if baseline is None: baseline = result['logical']
                else: expect(result['logical'], baseline, 'moving assignment observation-mask invariance')
                results.append(result)
    expect(sha256(args.qemu.read_bytes()).hexdigest(), digest, 'exact binary remained unchanged')
    with args.output.open('x') as stream:
        json.dump(dict(schema='fdisbull-scumm-moving-native-1', binary_sha256=digest,
            qualification='48 authored execution and 48 fault/dependency contexts; logical state, no rendering', cases=results), stream, indent=2)
        stream.write('\n')
    print('Moving visible native checks passed:48 execution +48 failure/dependency contexts')


if __name__ == '__main__': main()
