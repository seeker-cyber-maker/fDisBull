"""A second authored COM with two independently selected score regions."""
from hashlib import sha256
from pathlib import Path
import struct

import pytest

from fdisbull.dos_block_services import MAGIC, REPLY, REQUEST, SIZE, descriptor
from fdisbull.project import Project
from support.dos_block_fixture import score_package
from support.dos_process_fixture import assemble, digest
from test_qemu_dos_block_services_native import _request
from test_qemu_dos_process_native import (
    assert_completion, com_address, launch_options, process_disk, process_record,
    process_runtime, read_bytes,
)
from test_qemu_dosbox_keyboard_parity_native import _park


def test_two_regions_reselect_and_accumulate_in_guest(tmp_path, process_runtime, process_disk, record_property):
    assembly = Path(__file__).parent / 'fixtures/dos_block_regions.asm'
    code = assemble(tmp_path, 'regions', assembly.read_text(), process_runtime['nasm'])
    ready, applied, counters = struct.unpack_from('<3H', code, 6)
    assert code[2:6] == b'R2SC' and descriptor(code) == ready and counters == 0x100 + len(code)
    binary = tmp_path / 'ROUNDS.COM'
    binary.write_bytes(code)
    source = sha256(code).hexdigest()
    message = ' Café '.encode('cp437')
    database = tmp_path / 'rounds.fdb'
    with Project.create(database, binary, image='com') as project:
        project.analyze(max_instructions=128)
        package = project.store_uil_package('bonus', score_package((' Caf', 'é ')))['id']
        # Opposite winners, with the higher priority first in just one region.
        entries = [
            dict(region=11, mask=1, priority=9, implementation='original'),
            dict(region=11, mask=2, priority=2, implementation='uil', package=package),
            dict(region=29, mask=4, priority=2, implementation='original'),
            dict(region=29, mask=8, priority=9, implementation='uil', package=package),
        ]
        options = launch_options(process_runtime, process_disk)
        with project.debugger(process_runtime['executable'], tmp_path, **options) as debug:
            owner, run = debug.vm.process, debug.run_id
            info = process_record(debug)
            assert info['source_mapping']['source_sha256'] == source
            base = com_address(info, 0x100)
            assert debug.block_service('status')['state'] == 'unconfigured'

            def observe():
                values = struct.unpack('<3H', read_bytes(debug, com_address(info, counters), 6))
                return values, read_bytes(debug, 0xb8000, 22)[::2]

            def image():
                return read_bytes(debug, base, len(code))

            blank = bytes(REPLY.size)
            epoch = _request(debug, 'configure', None, entries=entries, mask=3)['epoch']
            expected = ((0, 0, 0), b' ' * 11)
            for sequence, (winner, left, right) in enumerate(((entries[0], 4, 9), (entries[3], 7, 4)), 1):
                _park(debug, com_address(info, ready), qemu=True)
                prefix = code[:-SIZE] + REQUEST.pack(MAGIC, ready, winner['region'], sequence, left, right)
                assert image() == prefix + blank and observe() == expected
                if sequence == 2:
                    # Region 29 is masked out. Neither the reply nor the
                    # sequence is consumed by this refusal or the stale epoch.
                    with pytest.raises(ValueError, match='No enabled implementation'):
                        _request(debug, 'begin', epoch)
                    assert image() == prefix + blank and observe() == expected
                    old = epoch
                    epoch = _request(debug, 'configure', old, entries=entries, mask=15)['epoch']
                    assert epoch != old
                    with pytest.raises(ValueError, match='selection epoch'):
                        _request(debug, 'begin', old)
                    assert debug.block_service('status')['last_sequence'] == 1
                    assert image() == prefix + blank and observe() == expected
                pending = _request(debug, 'begin', epoch)
                request = pending['request']
                assert pending['selected'] == winner and request['region'] == winner['region']
                assert request['sequence'] == sequence and request['inputs'] == [left, right]
                assert request['source_sha256'] == source and request['stop_offset'] == ready
                assert request['version_sha256'] == debug.version['sha256']
                assert request['capture_epoch'] == info['capture_epoch']
                assert request['image_sha256'] == sha256(prefix + blank).hexdigest()
                ticket = pending['ticket']
                if sequence == 1:
                    assert pending['state'] == 'ready' and not pending['remaining']
                    reply = REPLY.pack(1, 0, 0, b'')
                else:
                    events = pending['remaining']
                    assert pending['state'] == 'pending_host' and len(events) == 2
                    for event in reversed(events):
                        _request(debug, 'notify', epoch, ticket=ticket, event_id=event)
                    assert _request(debug, 'join', epoch, ticket=ticket, event_ids=events)['joined']
                    reply = REPLY.pack(2, 28, len(message), message)
                assert image() == prefix + blank and observe() == expected
                receipt = _request(debug, 'commit', epoch, ticket=ticket)
                assert receipt['delivery'] == 'readback-verified' and receipt['guest_consumed'] is None
                assert receipt['disposition'] == winner['implementation']
                assert receipt['response_sha256'] == sha256(reply).hexdigest()
                assert image() == prefix + reply and observe() == expected
                _park(debug, com_address(info, applied), qemu=True)
                expected = (((13, 1, 0), b'13' + b' ' * 9) if sequence == 1 else
                            ((41, 2, len(message)), b'13' + message + b'41 '))
                assert observe() == expected
            assert_completion(debug, debug.run(timeout_ms=10000), exit_code=41)
        assert owner.poll() == 0
    with Project(database) as reopened:
        events = reopened.debug_events(run)['events']
        replies = [row['evidence'] for row in events if row['operation'] == 'dos-block-response']
        assert [(item['request']['region'], item['score']) for item in replies] == [(11, None), (29, 28)]
        assert sum(row['operation'] == 'runtime-memory-write-attempt' for row in events) == 2
        assert reopened.debug_runs()['runs'][0]['ended']
    assert digest(binary) == source and digest(process_disk['image']) == process_disk['prepared_sha256']
    assert digest(process_runtime['boot_image']) == process_disk['source_sha256']
    record_property('source_sha256', source)
    record_property('package_sha256', package.removeprefix('uil:'))
    record_property('score_rounds_text_bytes', ','.join(map(str, expected[0])))
    record_property('display_cp437_hex', expected[1].hex())
