#!/usr/bin/env python3
"""Authored QMP checks for separately opted-in v2 live room objects.

All bytecode, index records and room resources are synthetic. Native execution
belongs to the designated guest owner. SPDX-License-Identifier: GPL-2.0-or-later
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import tempfile

from test_native import QMP, CheckFailure, expect
from test_room_native import fixture


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def room_fixture(*, duplicate=False, invalid=False, zero_id=False, sound=2, script=3, entry=bytes.fromhex("462800")) -> bytes:
    """Two authored old-bundle OBCD records with independently chosen fields.

    v2 old-bundle OBCD: ID +4 (u16), x +7, y/parent-state +8,
    width +9, parent +10, walk-x +11, walk-y +12, height/dir +13.
    """
    b = bytearray(96)
    b[0:2] = len(b).to_bytes(2, 'little')
    b[4:6] = (320).to_bytes(2, 'little')
    b[6:8] = (128).to_bytes(2, 'little')
    b[20], b[21], b[22], b[23] = 2, 38, int(bool(sound)), int(bool(script))
    b[26:28] = (92).to_bytes(2, 'little')
    for pos, value in ((28, 48), (30, 54), (32, 60), (34, 76)):
        b[pos:pos + 2] = value.to_bytes(2, 'little')
    cursor = 36
    if sound: b[cursor] = sound; cursor += 1
    if script: b[cursor] = script
    b[38] = 0  # present, empty box table
    # Image descriptors are bounded old-bundle resources.
    for off, ident in ((48, 1), (54, 1 if duplicate else 2)):
        b[off:off + 2] = (6).to_bytes(2, 'little')
        b[off + 4:off + 6] = ident.to_bytes(2, 'little')
    for off, ident, fields in ((60, 1, (2, 0x83, 4, 7, 5, 6, 0x2b)),
                                (76, 0 if zero_id else 1 if duplicate else 9 if invalid else 2,
                                 (7, 8, 3, 1, 9, 10, 0x1c))):
        b[off:off + 2] = (14).to_bytes(2, 'little')
        b[off + 4:off + 6] = ident.to_bytes(2, 'little')
        b[off + 7:off + 14] = bytes(fields)
    b = b[:92] + entry
    b[:2] = len(b).to_bytes(2, 'little')
    return bytes(b)


def prepare(directory: Path, *, duplicate=False, invalid=False,
            include_sound=True, include_script=True, zero_id=False, entry=bytes.fromhex("462800"),
            child=bytes.fromhex("00"), global5=bytes.fromhex("00")):
    directory = directory.resolve()
    room = room_fixture(duplicate=duplicate, invalid=invalid, zero_id=zero_id, entry=entry)
    scripts = {1: bytes.fromhex('7203462900'), 5: global5}
    if include_script: scripts[3] = child
    manifest_path = fixture(directory, scripts, {3: room})
    manifest = json.loads(manifest_path.read_text())
    receipt = {'schema': 'fdisbull-scumm-v2-intake-1',
               'archive_sha256': sha(b'authored archive'), 'index_sha256': sha(b'authored index'),
               'object_count': 3,
               'objects': [{'id': 0, 'owner': 0, 'state': 0},
                           {'id': 1, 'owner': 3, 'state': 4},
                           {'id': 2, 'owner': 6, 'state': 7}]}
    receipt_path = directory / 'receipt.json'
    receipt_path.write_text(json.dumps(receipt, sort_keys=True) + '\n')
    manifest['source_receipt_sha256'] = sha(receipt_path.read_bytes())
    manifest['archive_sha256'] = receipt['archive_sha256']
    manifest['index_sha256'] = receipt['index_sha256']
    if include_sound:
        data = b'\x05\x00\x91\xa2S'
        path = directory / 'resources/sound/002.bin'
        path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(data)
        manifest['resources'].append({'type': 'sound', 'id': 2, 'size': len(data),
                                      'sha256': sha(data), 'path': 'resources/sound/002.bin'})
    manifest_path.write_text(json.dumps(manifest, sort_keys=True) + '\n')
    return scripts[1], room, manifest_path, receipt_path


def fixture_only():
    from room_catalog import inspect_room_catalog
    with tempfile.TemporaryDirectory(prefix='object-authored-static-') as tmp:
        code, room, manifest, receipt = prepare(Path(tmp))
        m = json.loads(manifest.read_text())
        source = {'version': 2, 'code_sha256': sha(code), 'code_size': len(code),
                  'profile': 'amiga-v2-isolated', 'manifest_sha256': sha(manifest.read_bytes()),
                  'source_receipt_sha256': sha(receipt.read_bytes()), 'script_id': 1}
        binding = {'type': 'room', 'id': 3, 'size': len(room), 'available': True, 'sha256': sha(room)}
        catalog = inspect_room_catalog(room, room_id=3, source=source, resource_entry=binding)
        expect([o['obcd']['object_id'] for o in catalog['object_directory']['objects']], [1, 2],
               'independently authored object IDs')
        expect(catalog['dependencies'], {'sound_resource_ids': [2], 'script_resource_ids': [3]},
               'independently authored dependencies')



def json_get(q, prop):
    return json.loads(q.get(prop))


def open_fixture(binary, directory, *, mask=3, **options):
    code, room, manifest, receipt = prepare(directory, **options)
    q = QMP(binary, 2, code, 10, resource_manifest=manifest, root_slot=True,
            multi_global=True, room_transitions=True, room_objects=True, object_receipt=receipt)
    return code, room, manifest, receipt, q


def check_live(q, room, receipt, *, duplicate=False):
    q.set('scumm-root-pass', True)
    state = q.run()
    snap = json_get(q, 'scumm-room-json')
    expect(snap['target_sha256'], sha(room), 'whole room source identity')
    expect(snap['objects_initialized'], True, 'object initialization actually committed')
    expect(snap['geometry_initialized'], True, 'zero-box geometry initialized')
    expect((snap['box_count'], snap['box_flags']), (0, []), 'empty box geometry')
    expect((snap['dependencies_initialized'], snap['sound_ids'], snap['script_ids']),
           (True, [2], [3]), 'sound and script dependencies initialized')
    # Expected v2 packed values derived independently from pinned object.cpp.
    expected = [
      {'id':1, 'directory_index':0, 'local_slot':1, 'obim_offset':48, 'obcd_offset':60, 'obcd_size':14,
       'x':16, 'y':24, 'width':32, 'height':40, 'parent':7, 'parent_state':8,
       'walk_x':40, 'walk_y':48, 'direction':3, 'global_owner':3, 'global_state':4,
       'local_draw_state_initialized':False},
      {'id':2, 'directory_index':1, 'local_slot':2, 'obim_offset':54, 'obcd_offset':76, 'obcd_size':14,
       'x':56, 'y':64, 'width':24, 'height':24, 'parent':1, 'parent_state':0,
       'walk_x':72, 'walk_y':80, 'direction':4, 'global_owner':6, 'global_state':7,
       'local_draw_state_initialized':False},
    ]
    if duplicate:
        expected[1].update(id=1, global_owner=3, global_state=4)
    expect(snap['live_objects'], expected, 'all committed object fields')
    obj = json_get(q, 'scumm-object-json')
    expect((obj['enabled'], obj['count'], obj['receipt_sha256']), (True, 3, sha(receipt.read_bytes())),
           'global owner/state provenance')
    expect(obj['objects'][1:], [{'id':1, 'owner':3, 'state':4}, {'id':2, 'owner':6, 'state':7}],
           'receipt-bound nonzero global states')
    runtime = json_get(q, 'scumm-runtime-json')
    resources = {(r['type'], r['id']): r for r in runtime['resources']}
    expect((resources[('sound', 2)]['resident'], resources[('script', 3)]['resident']),
           (True, True), 'listed dependencies are resident')
    expect(state['vars'][40], 1, 'ENCD executed after object setup')
    expect((snap['complete'], snap['current_room']), (True, 3), 'headless transition completes')
    expect(json_get(q, 'scumm-room-json'), snap, 'room query purity')
    expect(json_get(q, 'scumm-object-json'), obj, 'object query purity')
    return state, snap, obj


def live_and_reset(binary):
    observed = None
    for mask in range(4):
        with tempfile.TemporaryDirectory(prefix='objects-native-') as tmp:
            code, room, manifest, receipt, machine = open_fixture(binary, Path(tmp), mask=mask)
            with machine as q:
                q.set('scumm-observation-mask', mask)
                state, snap, obj = check_live(q, room, receipt)
                evidence = (state['vars'], snap['live_objects'], obj['objects'])
                if observed is None: observed = evidence
                expect(evidence, observed, 'observation mask does not change object state')
                for reset in ('scumm-restart', 'system_reset'):
                    if reset == 'system_reset': q.reset()
                    else: q.set(reset, True)
                    expect(json_get(q, 'scumm-room-json')['live_objects'], [], 'reset clears room objects')
                    expect(json_get(q, 'scumm-object-json')['objects'], obj['objects'],
                           'reset restores nonzero global owner/state')
                    check_live(q, room, receipt)



def duplicate_live(binary):
    with tempfile.TemporaryDirectory(prefix='objects-duplicate-') as tmp:
        _, room, _, receipt, machine = open_fixture(binary, Path(tmp), duplicate=True)
        with machine as q:
            q.set('scumm-observation-mask', 3)
            _, snap, _ = check_live(q, room, receipt, duplicate=True)
            expect([x['id'] for x in snap['live_objects']], [1, 1], 'duplicate global ID preserves local slots')
            expect([x['x'] for x in snap['live_objects']], [16, 56], 'duplicate local geometry remains distinct')


def lights(binary, entry, *, blocked=False):
    with tempfile.TemporaryDirectory(prefix='objects-lights-') as tmp:
        _, _, _, _, machine = open_fixture(binary, Path(tmp), entry=entry)
        with machine as q:
            q.set('scumm-observation-mask', 3)
            expect((q.state()['vars'][12], json_get(q, 'scumm-room-json')['full_redraw']),
                   (0, False), 'initial lights and redraw')
            if blocked: q.set('scumm-step-budget', 1)
            q.set('scumm-root-pass', True)
            state=q.run(); snap=json_get(q, 'scumm-room-json')
            if blocked:
                expect((state['status'], snap['phase'], state['vars'][12], snap['full_redraw']),
                       (2, 'entry', 0, True), 'pre-c1 room setup and budget boundary')
                before=(state['vars'][12], snap['full_redraw'])
                state=q.run(); snap=json_get(q, 'scumm-room-json')
                expect((state['status'], state['vars'][12], snap['full_redraw'], snap['complete']),
                       (6, before[0], before[1], False), 'flashlight form blocks before mutation')
                again=q.run()
                expect((again['status'], again['vars'][12]), (6, 0), 'unsupported lights remains latched')
            else:
                expect((state['vars'][12], snap['full_redraw'], snap['complete']),
                       (11, True, True), 'v2 scalar lights and redraw')



def frozen_source(binary):
    with tempfile.TemporaryDirectory(prefix='objects-frozen-') as tmp:
        _, room, manifest, receipt, machine = open_fixture(binary, Path(tmp))
        with machine as q:
            # Only the temporary authored room file changes after startup.
            path = Path(tmp) / 'resources/room/003.bin'
            altered = bytearray(room); altered[67] ^= 1; path.write_bytes(altered)
            q.set('scumm-observation-mask', 3)
            _, snap, _ = check_live(q, room, receipt)
            expect(snap['target_sha256'], sha(room), 'native bank keeps admitted immutable bytes')


def mismatched_receipt(binary):
    with tempfile.TemporaryDirectory(prefix='objects-bad-receipt-') as tmp:
        code, _, manifest, receipt = prepare(Path(tmp))
        receipt.write_bytes(receipt.read_bytes() + b' ')
        try:
            with QMP(binary, 2, code, 10, resource_manifest=manifest, root_slot=True,
                     multi_global=True, room_transitions=True, room_objects=True,
                     object_receipt=receipt):
                raise CheckFailure('mismatched receipt unexpectedly admitted')
        except CheckFailure as exc:
            if 'mismatched receipt unexpectedly admitted' in str(exc): raise
            expect('receipt' in str(exc).lower(), True, 'receipt-specific startup rejection')


def receipt_option_order(binary):
    with tempfile.TemporaryDirectory(prefix='objects-option-order-') as tmp:
        code, room, manifest, receipt = prepare(Path(tmp))
        with QMP(binary, 2, code, 10, resource_manifest=manifest, root_slot=True,
                 multi_global=True, room_transitions=True, room_objects=True,
                 object_receipt=receipt, object_receipt_first=True,
                 repeat_resource_manifest=True) as q:
            check_live(q, room, receipt)

def rejected(binary, **options):
    with tempfile.TemporaryDirectory(prefix='objects-reject-') as tmp:
        code, room, manifest, receipt, machine = open_fixture(binary, Path(tmp), **options)
        with machine as q:
            before = json_get(q, 'scumm-object-json')
            q.set('scumm-root-pass', True)
            state = q.run()
            snap = json_get(q, 'scumm-room-json')
            expect((state['status'], state['pc'], state['retired']), (6, 0, 0),
                   'invalid object or missing dependency blocks before retirement')
            expect((snap['objects_initialized'], snap['live_objects'], snap['current_room'], snap['complete']),
                   (False, [], 0, False), 'rejection has no partial live object or publication')
            expect((snap['admitted'], snap['parsed'], snap['setup'], snap['published']),
                   (False, False, False, False), 'rejected preflight does not claim staged validation')
            expect(json_get(q, 'scumm-object-json'), before, 'rejection preserves global owner/state')



def unsupported_effect_boundaries(binary):
    # These are not lights or loadRoom. They must never retire as a fallthrough
    # or mutate VAR_CURRENT_LIGHTS in either opt-in room profile.
    for label, code in (('stop_script', bytes.fromhex('6202')),
                        ('chain_script', bytes.fromhex('4a02')),
                        ('actor_room', bytes.fromhex('2d0203'))):
        for object_profile in (False, True):
            with tempfile.TemporaryDirectory(prefix='objects-unsupported-') as tmp:
                _, room, manifest_path, receipt = prepare(Path(tmp))
                manifest = json.loads(manifest_path.read_text())
                root = next(x for x in manifest['resources'] if x['type']=='script' and x['id']==1)
                whole = (len(code)+4).to_bytes(2,'little') + b'\x91\xa2' + code
                root_path = Path(tmp) / root['path']; root_path.write_bytes(whole)
                root['size'], root['sha256'] = len(whole), sha(whole)
                manifest['code_sha256'] = sha(code)
                manifest_path.write_text(json.dumps(manifest, sort_keys=True) + '\n')
                with QMP(binary, 2, code, 10, resource_manifest=manifest_path, root_slot=True,
                         multi_global=True, room_transitions=True, room_objects=object_profile,
                         object_receipt=receipt if object_profile else None) as q:
                    q.set('scumm-root-pass', True); state=q.run()
                    expect((state['status'], state['pc'], state['retired'], state['vars'][12], state['fault_opcode']),
                           (6, 0, 0, 0, code[0]), f'{label} object_profile={object_profile} blocks atomically')


def custom_root(directory, code):
    _, _, manifest_path, receipt = prepare(directory)
    manifest = json.loads(manifest_path.read_text())
    root = next(x for x in manifest['resources'] if x['type']=='script' and x['id']==1)
    whole = (len(code)+4).to_bytes(2,'little') + b'\x91\xa2' + code
    (directory / root['path']).write_bytes(whole)
    root['size'], root['sha256'], manifest['code_sha256'] = len(whole), sha(whole), sha(code)
    manifest_path.write_text(json.dumps(manifest, sort_keys=True) + '\n')
    return manifest_path, receipt


def actor_costume(binary):
    # Actor 2 costume 4; direct and variable actor forms; highest encoded
    # direct destination (255) is valid and must not be treated as invalid.
    code=bytes.fromhex('130204041a2c0200712802f1292c71ff02712b00712d0c00')
    with tempfile.TemporaryDirectory(prefix='actor-costume-') as tmp:
        path=Path(tmp).resolve(); manifest,receipt=custom_root(path,code)
        with QMP(binary,2,code,10,resource_manifest=manifest,root_slot=True,multi_global=True,
                 room_transitions=True,room_objects=True,object_receipt=receipt) as q:
            q.set('scumm-observation-mask',3); q.set('scumm-root-pass',True);state=q.run()
            expect((state['status'],state['vars'][40],state['vars'][41],state['vars'][255],state['vars'][43],state['vars'][45]),
                   (3,4,4,4,0,0), 'direct/variable actor costume, destination 255 and actors 0/12')
    # The shared decoder recognizes the opcode, but the legacy room profile
    # retains its pre-existing fault boundary until explicitly opted in.
    code=bytes.fromhex('712802')
    with tempfile.TemporaryDirectory(prefix='actor-costume-legacy-') as tmp:
        path=Path(tmp).resolve(); manifest,_=custom_root(path,code)
        with QMP(binary,2,code,10,resource_manifest=manifest,root_slot=True,multi_global=True,
                 room_transitions=True) as q:
            q.set('scumm-root-pass',True);state=q.run()
            expect((state['status'],state['fault'],state['pc'],state['retired'],state['vars'][40]),
                   (5,1,0,0,0), 'legacy getActorCostume retains fault boundary')
    for actor in (13,24):
        code=bytes((0x71,40,actor))
        with tempfile.TemporaryDirectory(prefix='actor-costume-ambiguous-') as tmp:
            path=Path(tmp).resolve(); manifest,receipt=custom_root(path,code)
            with QMP(binary,2,code,10,resource_manifest=manifest,root_slot=True,multi_global=True,
                     room_transitions=True,room_objects=True,object_receipt=receipt) as q:
                q.set('scumm-root-pass',True);state=q.run()
                expect((state['status'],state['pc'],state['retired'],state['vars'][40]),
                       (6,0,0,0), f'ambiguous actor {actor} blocks atomically')
    code=bytes.fromhex('1a2c0d00f1282c')
    with tempfile.TemporaryDirectory(prefix='actor-costume-variable-ambiguous-') as tmp:
        path=Path(tmp).resolve(); manifest,receipt=custom_root(path,code)
        with QMP(binary,2,code,10,resource_manifest=manifest,root_slot=True,multi_global=True,
                 room_transitions=True,room_objects=True,object_receipt=receipt) as q:
            q.set('scumm-root-pass',True);state=q.run()
            expect((state['status'],state['pc'],state['retired'],state['vars'][40]),
                   (6,4,1,0), 'variable actor13 blocks without destination mutation')
    for label, code, pc, retired, fault in (
        ('actor_25',bytes.fromhex('712819'),0,0,6),
        ('actor_32',bytes.fromhex('712820'),0,0,6),
        ('indirect_index_256',bytes.fromhex('1a0e0001f1280e'),4,1,5)):
        with tempfile.TemporaryDirectory(prefix='actor-costume-invalid-') as tmp:
            path=Path(tmp).resolve(); manifest,receipt=custom_root(path,code)
            with QMP(binary,2,code,10,resource_manifest=manifest,root_slot=True,multi_global=True,
                     room_transitions=True,room_objects=True,object_receipt=receipt) as q:
                q.set('scumm-root-pass',True);state=q.run()
                expect((state['status'],state['fault'],state['pc'],state['retired'],state['vars'][40]),
                       (5,fault,pc,retired,0), label + ' faults without destination mutation')


def nested_transition_calls(binary):
    # Nested ENCD start executes child before entry continuation. A yielding
    # child retains its later scheduler slot; both original globals survive.
    cases = [('return', bytes.fromhex('462a00'), (1, 1)),
             ('yield', bytes.fromhex('462a80462a00'), (1, 2))]
    for label, child, expected in cases:
        with tempfile.TemporaryDirectory(prefix='object-nested-') as tmp:
            _, _, _, _, machine = open_fixture(binary, Path(tmp), entry=bytes.fromhex('4203462800'), child=child)
            with machine as q:
                q.set('scumm-observation-mask',3); q.set('scumm-root-pass',True)
                state=q.run(); room=json_get(q,'scumm-room-json')
                expect((state['vars'][40],state['vars'][42]),expected,label+' child and entry effects')
                expect((state['vars'][41],room['complete']),(1,True),label+' parent resumes after transition')
    # Faulting child must hold transition and block stale ENCD/root continuation.
    with tempfile.TemporaryDirectory(prefix='object-nested-fault-') as tmp:
        _, _, _, _, machine = open_fixture(binary, Path(tmp), entry=bytes.fromhex('4203462800'), child=b'\x54')
        with machine as q:
            q.set('scumm-root-pass',True);state=q.run(); room=json_get(q,'scumm-room-json')
            expect((state['status'],state['vars'][40],state['vars'][41],room['phase'],room['complete']),
                   (5,0,0,'entry',False), 'faulting child latches ENCD phase and caller')
            expect(q.run()['status'],5,'faulted nested child remains latched')
    with tempfile.TemporaryDirectory(prefix='object-global5-child-') as tmp:
        _, _, _, _, machine = open_fixture(binary, Path(tmp),
            global5=bytes.fromhex('4203462a00'), child=bytes.fromhex('462b80462b00'))
        with machine as q:
            q.set('scumm-root-pass',True);state=q.run();room=json_get(q,'scumm-room-json')
            expect((state['vars'][40],state['vars'][41],state['vars'][42],state['vars'][43],room['complete']),
                   (1,1,1,2,True),'yielded global5 child restores phase and caller')
    with tempfile.TemporaryDirectory(prefix='object-global5-child-block-') as tmp:
        _, _, _, _, machine = open_fixture(binary, Path(tmp),
            global5=bytes.fromhex('4203462a00'), child=bytes.fromhex('720300'))
        with machine as q:
            q.set('scumm-root-pass',True);state=q.run();room=json_get(q,'scumm-room-json')
            expect((state['status'],state['vars'][41],state['vars'][42],room['phase'],room['complete']),
                   (6,0,0,'global5',False),'blocked descendant cannot resume global5 or root')
            expect(q.run()['status'],6,'blocked nested descendant remains latched')
    # Self-restart of transition-owned global5 is explicitly unsupported:
    # no stale global5 continuation or caller can be reported complete.
    with tempfile.TemporaryDirectory(prefix='object-global5-self-') as tmp:
        _, _, _, _, machine = open_fixture(binary, Path(tmp), global5=bytes.fromhex('4205462a00'))
        with machine as q:
            q.set('scumm-root-pass',True);state=q.run();room=json_get(q,'scumm-room-json')
            expect((state['status'],state['vars'][42],state['vars'][41],room['phase'],room['complete']),
                   (6,0,0,'global5',False),'global5 self-restart blocked without stale continuation')

def main():
    p = argparse.ArgumentParser()
    p.add_argument('--qemu', type=Path)
    p.add_argument('--output', type=Path)
    p.add_argument('--fixture-only', action='store_true')
    args = p.parse_args()
    fixture_only()
    if args.fixture_only:
        print('authored object fixture verified; no guest launched')
        return
    if args.qemu is None or args.output is None: p.error('--qemu and --output required')
    unsupported_effect_boundaries(args.qemu)
    actor_costume(args.qemu)
    nested_transition_calls(args.qemu)
    live_and_reset(args.qemu)
    duplicate_live(args.qemu)
    rejected(args.qemu, invalid=True)
    rejected(args.qemu, zero_id=True)
    frozen_source(args.qemu)
    mismatched_receipt(args.qemu)
    receipt_option_order(args.qemu)
    rejected(args.qemu, include_sound=False)
    rejected(args.qemu, include_script=False)
    lights(args.qemu, bytes.fromhex('700b000000'))
    lights(args.qemu, bytes.fromhex('1a2c0b00f02c000000'))
    lights(args.qemu, bytes.fromhex('700b000100'), blocked=True)
    args.output.write_text(json.dumps({'passed': True, 'masks': [0,1,2,3],
      'cases': ['unsupported_effect_boundaries', 'actor_costume', 'nested_transition_calls', 'live_reset', 'duplicate_preserved', 'invalid_id', 'zero_id', 'frozen_source', 'mismatched_receipt', 'receipt_option_order', 'missing_sound', 'missing_script', 'lights_direct', 'lights_variable', 'lights_c1_block']}) + '\n')
    print('authored live object native checks passed')


if __name__ == '__main__': main()
