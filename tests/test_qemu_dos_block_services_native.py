"""Run the cooperating program with no application plugin or DOSBox process."""
from hashlib import sha256
import json
import os
from pathlib import Path
import struct

import pytest

import fdisbull
from fdisbull.dos_block_services import REPLY
from fdisbull.project import Project
from support.dos_block_fixture import choices, score_package
from support.dos_process_fixture import assemble, digest
from test_qemu_dos_process_native import com_address, launch_options, process_disk, process_runtime
from test_qemu_dosbox_keyboard_parity_native import _park


def _guest(directory, runtime):
    asm = Path(fdisbull.__file__).parent / 'dos_guest/score_service.asm'
    code = assemble(directory, 'cooperative', asm.read_text(), runtime['nasm'])
    assert code[2:6] == b'SCOR'
    binary = directory / 'SCORE.COM'
    binary.write_bytes(code)
    return binary, code, struct.unpack('<3H', code[6:12])


def _request(debug, action, epoch, **args):
    return debug.block_service(action, session_id=debug.session_id, epoch=epoch, **args)


def _run_text(debug, epoch):
    proposed = _request(debug, 'begin', epoch)
    assert proposed['state'] == 'pending_host' and proposed['request']['inputs'] == [7, 5]
    assert proposed['selected']['implementation'] == 'uil'
    ids = proposed['remaining']
    ticket = proposed['ticket']
    assert len(ids) == 2
    assert not _request(debug, 'notify', epoch, ticket=ticket, event_id=ids[1])['duplicate']
    assert _request(debug, 'notify', epoch, ticket=ticket, event_id=ids[1])['duplicate']
    joined = _request(debug, 'join', epoch, ticket=ticket, event_ids=[ids[1]])
    assert joined['joined'] and joined['remaining'] == ids[:1]
    with pytest.raises(ValueError, match='Join'):
        _request(debug, 'commit', epoch, ticket=ticket)
    _request(debug, 'notify', epoch, ticket=ticket, event_id=ids[0])
    assert _request(debug, 'join', epoch, ticket=ticket, event_ids=ids)['state'] == 'ready'
    committed = _request(debug, 'commit', epoch, ticket=ticket)
    assert committed['state'] == 'committed' and committed['score'] == 35
    assert committed['disposition'] == 'uil' and committed['guest_consumed'] is None
    with pytest.raises(ValueError, match='consumed'):
        _request(debug, 'commit', epoch, ticket=ticket)
    return committed


def _bytes(debug, address, length):
    return bytes.fromhex(debug.memory(address, length=length, space='physical')['hex'])


def _test_sequence(debug, choices_, labels, record_property):
    assert debug.call('agent.capabilities')['native_capabilities']['dos_block_services']['response_owner'] == 'guest'
    assert debug.block_service('status')['state'] == 'unconfigured'
    info = debug.dos_process_info()
    ready, applied, data = [com_address(info, offset) for offset in labels]
    response = data - REPLY.size
    first = _request(debug, 'configure', None, entries=choices_, mask=1)['epoch']
    with pytest.raises(ValueError, match='declared DOS block request'):
        _request(debug, 'begin', first)

    def counters():
        return struct.unpack('<5H', _bytes(debug, data, 10))

    def reach(pc):
        _park(debug, pc, qemu=True)

    reach(ready)
    original = _request(debug, 'begin', first)
    assert original['state'] == 'ready' and original['request']['sequence'] == 1
    assert original['selected']['implementation'] == 'original'
    assert _bytes(debug, response, REPLY.size) == bytes(REPLY.size)
    committed = _request(debug, 'commit', first, ticket=original['ticket'])
    assert committed['disposition'] == 'original' and committed['score'] is None
    assert _bytes(debug, response, REPLY.size) == REPLY.pack(1, 0, 0, b'')
    assert counters() == (0, 0, 0, 0, 0)
    reach(applied)
    assert counters() == (1, 0, 0, 12, 0)

    reach(ready)
    second = _request(debug, 'configure', first, entries=choices_, mask=3)['epoch']
    assert first != second
    with pytest.raises(ValueError, match='selection epoch'):
        _request(debug, 'begin', first)
    before = _request(debug, 'begin', second)
    assert before['request']['sequence'] == 2
    _request(debug, 'notify', second, ticket=before['ticket'], event_id=before['remaining'][0])
    saved = debug.save_state(name='pending-score.qcow2')
    machine, sid = debug.vm.process, debug.session_id
    restored = debug.load_state(saved['artifact'])
    assert restored['source_binding_restored'] and debug.session_id != sid and machine.poll() == 0
    assert debug.block_service('status')['state'] == 'unconfigured'
    assert _bytes(debug, response, REPLY.size) == bytes(REPLY.size)
    with pytest.raises(ValueError, match='session_id'):
        debug.block_service('cancel', session_id=sid, epoch=second, ticket=before['ticket'])
    current = _request(debug, 'configure', None, entries=choices_, mask=3)['epoch']
    with pytest.raises(ValueError, match='ticket'):
        _request(debug, 'commit', current, ticket=before['ticket'])
    planned = _run_text(debug, current)
    assert _bytes(debug, response, REPLY.size) == REPLY.pack(2, 35, 13, b'Score updated')
    assert counters() == (1, 0, 0, 12, 0)
    # A response already verified in RAM survives a second owner change.
    # It must be consumed by the application once, without another ticket.
    answered = debug.save_state(name='answered-score.qcow2')
    previous, sid = debug.vm.process, debug.session_id
    assert debug.load_state(answered['artifact'])['source_binding_restored']
    assert previous.poll() == 0 and debug.session_id != sid
    current = _request(debug, 'configure', None, entries=choices_, mask=3)['epoch']
    with pytest.raises(ValueError, match='unanswered'):
        _request(debug, 'begin', current)
    assert _bytes(debug, response, REPLY.size) == REPLY.pack(2, 35, 13, b'Score updated')
    assert counters() == (1, 0, 0, 12, 0)
    reach(applied)
    assert counters() == (1, 1, 0, 35, 13)
    assert _bytes(debug, 0xb8000, 26)[::2] == b'Score updated'

    reach(ready)
    cancel = _request(debug, 'begin', current)
    assert cancel['request']['sequence'] == 3
    _request(debug, 'notify', current, ticket=cancel['ticket'], event_id=cancel['remaining'][1])
    receipt = _request(debug, 'cancel', current, ticket=cancel['ticket'])
    assert receipt['state'] == 'cancelled' and receipt['score'] is None
    assert _bytes(debug, response, REPLY.size) == REPLY.pack(3, 0, 0, b'')
    with pytest.raises(ValueError, match='consumed'):
        _request(debug, 'notify', current, ticket=cancel['ticket'], event_id=cancel['remaining'][0])
    reach(applied)
    assert counters() == (1, 1, 1, 35, 13)
    assert _bytes(debug, 0xb8000, 28)[::2] == b'Score updated '
    record_property('block_counts_and_score', ','.join(map(str, counters())))
    record_property('block_checkpoint_sha256', saved['sha256'])
    record_property('answered_checkpoint_sha256', answered['sha256'])
    record_property('block_reply_sha256', planned['response_sha256'])
    result = debug.run(timeout_ms=10000)
    assert result['outcome'] == 'guest_exit' and result['process']['termination']['code'] == 37


def test_guest_executes_only_original_selected_uil_or_cancel_after_restore(
        tmp_path, process_runtime, process_disk, record_property):
    tool = os.environ.get('FDISBULL_QEMU_IMG')
    if not tool:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_DOS') == '1':
            pytest.fail('Select the native process checkpoint tool')
        pytest.skip('Select FDISBULL_QEMU_IMG for block service recovery')
    binary, code, labels = _guest(tmp_path, process_runtime)
    db = tmp_path / 'score.fdb'
    with Project.create(db, binary, image='com') as project:
        project.analyze(max_instructions=128)
        package = Path(fdisbull.__file__).parent / 'data/dos-score-service.json'
        revision = project.store_uil_package('score', json.loads(package.read_text()))['id']
        options = launch_options(process_runtime, process_disk, qemu_checkpoint_tool=tool)
        with project.debugger(str(process_runtime['executable']), tmp_path, **options) as debug:
            run = debug.run_id
            _test_sequence(debug, choices(revision), labels, record_property)
            final = debug.vm.process
        assert final.poll() == 0
    with Project(db) as project:
        events = project.debug_events(run)['events']
        receipts = [e['evidence'] for e in events if e['operation'] == 'dos-block-response']
        assert [r['disposition'] for r in receipts] == ['original', 'uil', 'cancelled']
        assert all(r['guest_consumed'] is None and r['delivery'] == 'readback-verified' for r in receipts)
        assert project.uil_package_info(revision)['id'] == revision
    assert binary.read_bytes() == code
    assert digest(process_disk['image']) == process_disk['prepared_sha256']
    record_property('source_sha256', sha256(code).hexdigest())
    record_property('block_package_sha256', revision.removeprefix('uil:'))


def test_json_service_commits_an_ordered_cp437_reply_without_guest_execution(
        tmp_path, process_runtime, process_disk, record_property):
    from test_qemu_game_cli_native import _end, _server

    binary, code, labels = _guest(tmp_path, process_runtime)
    db = tmp_path / 'agent.fdb'
    with Project.create(db, binary, image='com') as project:
        revision = project.store_uil_package('score', score_package(('Café ', '35')))['id']
    with _server(db, tmp_path / 'serve.log', []) as (invoke, request):
        run = invoke('debug-launch', executable=str(process_runtime['executable']), game_dir=str(tmp_path),
                     **launch_options(process_runtime, process_disk))['run']

        def call(op, **params):
            return invoke('debug-' + op, run=run, **params)

        def park(address):
            point = call('breakpoint', address=hex(address))['breakpoint_id']
            result = call('run', timeout_ms=10000)
            assert result['outcome'] == 'breakpoint'
            assert point in result['session']['stop_reason']['breakpoint_ids']
            call('delete-breakpoint', breakpoint_id=point)

        base = int(call('registers')['linear_pc'], 0) - 0x100
        ready, applied, data = [base + offset for offset in labels]
        park(ready)
        status = call('block-service', action='status')
        assert status['state'] == 'unconfigured'
        sid = status['session_id']
        epoch = call('block-service', action='configure', session_id=sid,
                     epoch=None, entries=choices(revision), mask=3)['epoch']
        pending = call('block-service', action='begin', epoch=epoch, session_id=sid)
        proof = dict(epoch=epoch, session_id=sid, ticket=pending['ticket'])
        for event_id in reversed(pending['remaining']):
            assert not call('block-service', action='notify', event_id=event_id, **proof)['duplicate']
        assert call('block-service', action='join', event_ids=pending['remaining'], **proof)['joined']
        result = call('block-service', action='commit', **proof)
        assert result['delivery'] == 'readback-verified' and result['guest_consumed'] is None
        expected = 'Café 35'.encode('cp437')
        assert result['response_sha256'] == sha256(REPLY.pack(2, 35, len(expected), expected)).hexdigest()
        duplicate = request('debug-block-service', project=str(db), run=run, action='commit', **proof)
        assert not duplicate['ok'] and 'consumed' in duplicate['error']['message']
        assert int(call('registers')['linear_pc'], 0) == ready
        assert call('memory', address=hex(data), length=10)['hex'] == '00' * 10
        park(applied)
        assert bytes.fromhex(call('memory', address='0xb8000', length=2*len(expected))['hex'])[::2] == expected
        counts = bytes.fromhex(call('memory', address=hex(data), length=10)['hex'])
        assert struct.unpack('<5H', counts) == (0, 1, 0, 35, len(expected))
        for _ in range(2):
            park(ready)
            request_row = call('block-service', action='begin', epoch=epoch, session_id=sid)
            cancelled = call('block-service', action='cancel', epoch=epoch,
                             session_id=sid, ticket=request_row['ticket'])
            assert cancelled['state'] == 'cancelled'
            park(applied)
        counts = bytes.fromhex(call('memory', address=hex(data), length=10)['hex'])
        assert struct.unpack('<5H', counts) == (0, 1, 2, 35, len(expected))
        exit_result = call('run', timeout_ms=10000)
        assert exit_result['outcome'] == 'guest_exit' and exit_result['process']['termination']['code'] == 37
        _end(invoke, run)
    assert binary.read_bytes() == code and digest(process_disk['image']) == process_disk['prepared_sha256']
    record_property('source_sha256', sha256(code).hexdigest())
    record_property('block_json_text', expected.hex())
    record_property('block_json_counts', counts.hex())
    record_property('block_package_sha256', revision.removeprefix('uil:'))
