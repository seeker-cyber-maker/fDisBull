"""One real COM increment through the two public CPU/RAM undo clients."""
from hashlib import sha256
import json
import os
from pathlib import Path

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import BASELINE_CONFIG, digest, prepare_dos_baseline
from test_paired_history_deadline_native import MAX_BYTES, _artifacts, _verify_delivery
from test_paired_tracking_lifetime import FOREIGN_RUN
from test_qemu_dos_checkpoint_rpc_native import PROGRAM
from test_qemu_dos_workloads_native import workload_runtime
from test_qemu_dosbox_parity_native import _exit_code, _ip, _word
from test_qemu_game_cli_native import _end, _number, _server


# RESUME.COM sets AX and DS:0120h to 1234h, increments the word and exits 37.
SOURCE_HASH = sha256(PROGRAM).hexdigest()
WORD_OFFSET = 0x20
BEFORE = (0x106, 0x1234, 0x1234)
AFTER = (0x10a, 0x1234, 0x1235)


def _save(invoke, qemu, address):
    start = dict(op='delta-start', ranges=[dict(address=hex(address), length=2)],
                 max_steps=1, max_bytes=MAX_BYTES)
    script = dict(format='fdisbull-script-1', steps=[
        start, dict(op='delta-record', count=1, timeout_ms=10000), dict(op='delta-status')])
    if qemu:
        # DOSBox-X always includes its exposed real-mode register set.
        script['backend'] = 'qemu-dos'
        start['registers'] = ['rax', 'rip']
    saved = invoke('debug-save-script', name='increment.json', script=script)
    data = json.dumps(script, sort_keys=True, separators=(',', ':')).encode()
    assert saved['sha256'] == sha256(data).hexdigest()
    return saved


def _observe(call, qemu, address):
    """Return the common guest result, the exact selection and the exposed bank."""
    regs = call('registers')
    assert _word(regs, 'cs') == _word(regs, 'ds')
    if qemu:
        bank = regs['registers']
        selected = {key: bank[key] for key in ('rax', 'rip')}
        ip = _word(regs, 'rip')
        assert address == _word(regs, 'ds') * 16 + 0x120
        raw = call('memory', address=hex(address), length=2, space='physical')
    else:
        assert regs['cpu_mode'] == 'real'
        bank = selected = {key: regs[key] for key in ('general', 'segments', 'flags', 'instruction_pointer')}
        ip = _ip(regs)
        raw = call('memory', address=hex(address), length=2, view='static')
    data = bytes.fromhex(raw['hex'])
    assert len(data) == 2
    return (ip, _word(regs, 'ax', 'eax', 'rax'), int.from_bytes(data, 'little')), selected, bank


def _refused(request, database, run, operation, reason, **params):
    reply = request('debug-' + operation, project=str(database), run=run, **params)
    assert not reply['ok'] and reply['error']['type'] == 'ValueError'
    assert reason in reply['error']['message']


def _verify_artifact(rows, receipt, kind):
    row, = [entry for entry in rows.values() if entry['kind'] == kind]
    assert row['id'] == receipt['artifact'] and row['sha256'] == receipt['sha256']
    assert row['size'] == receipt['size'] > 0
    return row


def _exercise(directory, options, record_property):
    qemu = options['backend'] == 'qemu-dos'
    role = 'qemu' if qemu else 'dosbox'
    emulator = digest(options['executable'])
    game = directory / 'game'
    game.mkdir(parents=True)
    source = game / 'RESUME.COM'
    source.write_bytes(PROGRAM)
    database, foreign = directory / 'undo.fdb', directory / 'foreign.fdb'
    with Project.create(database, source, image='com') as project:
        project.analyze(max_instructions=64)
        static = project.regions(1)[0].start
    with Project.create(foreign, source, image='com') as other:
        assert other.regions(1)[0].start == static

    with _server(database, directory / 'server.log', []) as (invoke, request):
        saved = _save(invoke, qemu, static + WORD_OFFSET)
        launch = invoke('debug-launch', game_dir=str(game), **options)
        run = launch['run']

        def call(method, **params):
            return invoke('debug-' + method, run=run, **params)

        try:
            mapping = launch['mapping']
            assert mapping['source_sha256'] == SOURCE_HASH
            if qemu:
                assert mapping['runtime_inputs']['qemu_image']['sha256'] == emulator
                assert mapping['capabilities']['rewind']
                base = _number(call('dos-process')['source_mapping']['runtime_base'])
            else:
                assert mapping['emulator_sha256'] == emulator
                assert all(mapping['capabilities'][key] for key in ('save_states', 'register_edit'))
                base = static
            address = base + WORD_OFFSET
            point = call('breakpoint', address=static + BEFORE[0] - 0x100, view='static')
            stop = call('run', timeout_ms=10000)
            assert stop['outcome'] == 'breakpoint'
            reason = stop['session']['stop_reason']
            ids = reason['breakpoint_ids'] if qemu else [reason['breakpoint_id']]
            assert ids == [point['breakpoint_id']]
            call('delete-breakpoint', breakpoint_id=point['breakpoint_id'])
            before = _observe(call, qemu, address)
            assert before[0] == BEFORE

            report = call('script', script_id=saved['script_id'], timeout_ms=60000)
            assert report['run'] == run and report['script_sha256'] == saved['sha256']
            assert report['ok'] and report['completed_steps'] == report['requested_steps'] == 3, report['error']
            root, record, advanced = (step['result'] for step in report['steps'])
            assert root['valid'] and root['cursor'] == root['captures_used'] == 0
            assert root['max_steps'] == 1 and root['max_bytes'] == MAX_BYTES
            interval, = root['ranges']
            assert _number(interval['address']) == static + WORD_OFFSET and interval['length'] == 2
            anchor = root['anchor']
            assert record['recorded_count'] == record['requested_count'] == 1
            item, = record['records']
            assert item['index'] == 1
            assert advanced == record['history'] == call('delta-status')
            assert advanced['valid'] and advanced['history'] == root['history']
            assert advanced['anchor'] == anchor and advanced['cursor'] == advanced['captures_used'] == 1
            if qemu:
                assert root['registers'] == ['rax', 'rip'] and _number(interval['linear']) == address
                assert record['outcome'] == 'completed'
                assert advanced['interval'] == 'observed native single-step stop'
                assert advanced['instruction_retirement'] == 'unknown'
                delta = item
            else:
                assert advanced['unit'] == 'next-fetch interval' and advanced['instruction_completion'] == 'unknown'
                assert item['changed_bytes'] == 1 and item['changed_registers'] >= 1
                delta = item['delta']
            assert advanced['delta_bytes_used'] == delta['size']
            after = _observe(call, qemu, address)
            assert after[0] == AFTER and after[1] != before[1]

            # Identical source bytes and a real run ID cannot transfer ownership.
            _refused(request, foreign, run, 'delta-rewind', FOREIGN_RUN, count=1)
            assert call('delta-status') == advanced and _observe(call, qemu, address) == after
            undo = call('delta-rewind', count=1)
            assert undo['partial_restored']
            for field in ('full_machine_restored', 'devices_restored', 'resume_safe', 'execution_allowed'):
                assert undo[field] is False
            frozen = call('delta-status')
            assert frozen == undo['history'] and frozen['history'] == root['history']
            assert frozen['frozen'] and not frozen['execution_allowed'] and frozen['cursor'] == 0
            assert frozen['anchor'] == anchor and frozen['captures_used'] == 1
            if qemu:
                assert not undo['host_files_restored'] and not frozen['valid']
                assert frozen['provenance_bytes_used'] == undo['provenance']['size']
            else:
                assert frozen['valid'] and undo['rewound_count'] == 1 and not frozen['disk_restore']
                assert frozen['partial_restored'] and frozen['experiment'] is None
            partial = _observe(call, qemu, address)
            assert partial[:2] == before[:2]
            _refused(request, foreign, run, 'delta-recover', FOREIGN_RUN)
            _refused(request, database, run, 'run', 'frozen', timeout_ms=5000)
            assert call('delta-status') == frozen and _observe(call, qemu, address) == partial

            recovered = call('delta-recover')
            restore = recovered['restore']
            assert recovered['full_native_anchor_loaded']
            assert restore['artifact'] == anchor['artifact'] and restore['sha256'] == anchor['sha256']
            status = call('delta-status')
            assert status == recovered['history'] and status['execution_allowed']
            assert not status['valid'] and not status['frozen']
            if qemu:
                assert restore['source_binding_restored'] and not restore['host_files_restored']
                assert restore['capture_epoch'] != launch['process']['capture_epoch']
            else:
                assert recovered['anchor'] == anchor and status['resume_safe']
            assert _observe(call, qemu, address) == before
            _refused(request, database, run, 'delta-rewind', 'No valid', count=1)
            assert _observe(call, qemu, address) == before
            # A fresh continuation from the recovered anchor must reproduce
            # the selected CPU and word even though the undo cursor is gone.
            frontier = call('breakpoint', address=static + AFTER[0] - 0x100, view='static')['breakpoint_id']
            stopped = call('run', timeout_ms=10000)
            assert stopped['outcome'] == 'breakpoint'
            reason = stopped['session']['stop_reason']
            assert (reason['breakpoint_ids'] if qemu else [reason['breakpoint_id']]) == [frontier]
            replay = _observe(call, qemu, address)
            assert replay[:2] == after[:2]
            call('delete-breakpoint', breakpoint_id=frontier)
            exit_code = _exit_code(call('run', timeout_ms=10000), qemu=qemu)
            assert exit_code == 37
        finally:
            _end(invoke, run)
        _refused(request, database, run, 'delta-status', FOREIGN_RUN)
        history, = invoke('debug-runs')['runs']
        assert history['id'] == run and history['ended']
        rows = _artifacts(invoke, run)
        _verify_delivery(rows, report)
        state = _verify_artifact(rows, anchor, 'state')
        link = _verify_artifact(rows, delta, 'cpu-ram-delta')['metadata']
        assert link['history'] == root['history'] and link['index'] == 1
        assert link['parent_sha256'] == anchor['sha256']
        if qemu:
            provenance = _verify_artifact(rows, undo['provenance'], 'cpu-ram-delta-undo')
            record_property('qemu_undo_sha256', provenance['sha256'])
        else:
            assert state['metadata']['format'] == 'dosbox-x-native'
            trace = rows[item['trace_artifact']]
            assert trace['kind'] == 'trace'
            record_property('dosbox_trace_sha256', trace['sha256'])
    with Project(foreign) as other:
        assert other.debug_runs()['runs'] == [] and other.debug_artifacts()['artifacts'] == []
    assert source.read_bytes() == PROGRAM
    record_property(role + '_sha256', emulator)
    record_property(role + '_script_sha256', saved['sha256'])
    record_property(role + '_anchor_sha256', anchor['sha256'])
    record_property(role + '_delta_sha256', delta['sha256'])
    record_property(role + '_captured_intervals', frozen['captures_used'])
    record_property(role + '_restored_replay_word', replay[0][2])
    return before[0], after[0], partial[0], exit_code


def test_paired_cpu_undo_routes(tmp_path, workload_runtime, record_property):
    rt = workload_runtime
    tool = os.environ.get('FDISBULL_QEMU_IMG')
    if not tool:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1':
            pytest.fail('Paired CPU undo requires FDISBULL_QEMU_IMG')
        pytest.skip('Supply FDISBULL_QEMU_IMG for paired CPU undo')
    tool = Path(tool).expanduser().resolve(strict=True)
    disk = prepare_dos_baseline(rt['boot_image'], tmp_path / 'undo.img', rt['mcopy'],
                                config=b'SWITCHES=/F\r\n' + BASELINE_CONFIG)
    legacy = dict(backend='dosbox', executable=str(rt['dosbox']))
    native = dict(backend='qemu-dos', executable=str(rt['qemu']), dos_boot_image=str(disk['image']),
                  dos_startup_batch='FDAUTO.BAT', dos_mcopy=str(rt['mcopy']), qemu_transport='pipe',
                  qemu_firmware=str(rt['firmware']), qemu_clock='virtual', qemu_checkpoint_tool=str(tool),
                  boot_timeout_ms=60000)
    right = _exercise(tmp_path / 'native', native, record_property)
    left = _exercise(tmp_path / 'legacy', legacy, record_property)
    assert left == right == (BEFORE, AFTER, BEFORE, 37)
    assert digest(rt['boot_image']) == rt['boot_sha256']
    assert digest(disk['image']) == disk['prepared_sha256']
    record_property('program_sha256', SOURCE_HASH)
    record_property('boot_image_sha256', rt['boot_sha256'])
    record_property('prepared_boot_sha256', disk['prepared_sha256'])
    record_property('qemu_img_sha256', digest(tool))
    for label, observation in zip(('before', 'recorded', 'undone'), left[:3]):
        record_property(label + '_ip', observation[0])
        record_property(label + '_ax', observation[1])
        record_property(label + '_word', observation[2])
    record_property('guest_exit', left[3])
