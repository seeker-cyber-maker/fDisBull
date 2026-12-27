"""An out-of-range script reference cannot authorize a rewind interval."""
from hashlib import sha256
import json
import os
from pathlib import Path

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import BASELINE_CONFIG, digest, prepare_dos_baseline
from test_paired_tracking_lifetime import FOREIGN_RUN, NEXT_IP, PROGRAM, SAVED_IP, SOURCE_HASH
from test_qemu_dos_workloads_native import workload_runtime
from test_qemu_dosbox_parity_native import _exit_code, _ip, _word
from test_qemu_game_cli_native import _end, _server


# TRACK.COM settles video in the guest, loads AX and BX, and increments BX once.
INC_IP = SAVED_IP + 3
MAX_BYTES = 256 * 1024 * 1024


def _save(invoke, qemu, name, timeout):
    script = dict(format='fdisbull-script-1', steps=[
        {'op': 'rewind-status', 'as': 'root'},
        {'op': 'rewind-record', 'count': 1, 'timeout_ms': timeout},
        {'op': 'rewind-status'},
    ])
    if qemu:
        script['backend'] = 'qemu-dos'
    expected = sha256(json.dumps(script, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    saved = invoke('debug-save-script', name=name, script=script)
    assert saved['sha256'] == expected
    return saved


def _cpu(call):
    regs = call('registers', view='dos')
    assert regs['cpu_mode'] == 'real' and _word(regs, 'cs') == _word(regs, 'ds')
    assert _word(regs, 'ax', 'eax') == 0x1234
    return _ip(regs), _word(regs, 'bx', 'ebx')


def _script(call, saved, run):
    # The valid per-step request must fit inside a shorter outer script budget.
    result = call('script', script_id=saved['script_id'], timeout_ms=60000)
    assert result['run'] == run and result['script_sha256'] == saved['sha256']
    assert result['requested_steps'] == 3
    return result


def _artifacts(invoke, run):
    rows = invoke('debug-artifacts', run=run)['artifacts']
    assert all(row['run'] == run for row in rows)
    return {row['id']: row for row in rows}


def _history_evidence(rows):
    # Even a refused script retains its own source and result artifacts.
    return {key: (row['kind'], row['sha256'], row['size']) for key, row in rows.items()
            if row['kind'] in ('state', 'trace', 'rewind-history')}


def _verify_delivery(rows, report):
    script = rows[report['script_artifact']]
    assert script['kind'] == 'script' and script['sha256'] == report['script_sha256']
    receipt = rows[report['artifact']]
    assert receipt['kind'] == 'script-result' and receipt['metadata']['ok'] is report['ok']
    assert receipt['metadata']['completed_steps'] == report['completed_steps']


def _exercise(directory, options, record_property):
    qemu = options['backend'] == 'qemu-dos'
    role = 'qemu' if qemu else 'dosbox'
    emulator = digest(options['executable'])
    game = directory / 'game'
    game.mkdir(parents=True)
    source = game / 'TRACK.COM'
    source.write_bytes(PROGRAM)
    database = directory / 'history.fdb'
    with Project.create(database, source, image='com') as project:
        project.analyze(max_instructions=64)
        static = project.regions(1)[0].start
    retained = []
    with _server(database, directory / 'server.log', retained) as (invoke, request):
        invalid = _save(invoke, qemu, 'invalid.json', '$root.max_bytes')
        valid = _save(invoke, qemu, 'valid.json', 600000)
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
            else:
                assert mapping['emulator_sha256'] == emulator and mapping['capabilities']['save_states']
            point = call('breakpoint', address=static + INC_IP - 0x100, view='static')
            assert call('run', timeout_ms=10000)['outcome'] == 'breakpoint'
            call('delete-breakpoint', breakpoint_id=point['breakpoint_id'])
            before = _cpu(call)
            assert before == (INC_IP, 0x5678)
            root = call('rewind-start', max_steps=4, max_bytes=MAX_BYTES)
            assert root['valid'] and root['max_bytes'] == MAX_BYTES
            assert root['captures_used'] == (1 if qemu else 0)
            assert _cpu(call) == before and call('rewind-status') == root
            initial = _history_evidence(_artifacts(invoke, run))

            refused = _script(call, invalid, run)
            assert not refused['ok'] and refused['completed_steps'] == 1
            first, rejected = refused['steps']
            assert first['ok'] and first['result'] == root
            error = refused['error']
            assert error['index'] == 1 and error['op'] == 'rewind-record' and error['type'] == 'ValueError'
            assert 'timeout_ms' in error['message'] and '600000' in error['message']
            assert not rejected['ok'] and rejected['error'] == error and 'result' not in rejected
            assert _cpu(call) == before and call('rewind-status') == root
            after_refusal = _artifacts(invoke, run)
            _verify_delivery(after_refusal, refused)
            assert _history_evidence(after_refusal) == initial

            accepted = _script(call, valid, run)
            assert accepted['ok'] and accepted['completed_steps'] == 3, accepted['error']
            start, recorded, advanced = (step['result'] for step in accepted['steps'])
            assert start == root and recorded['recorded_count'] == recorded['requested_count'] == 1
            item, = recorded['records']
            after = _cpu(call)
            assert after == (NEXT_IP, 0x5679)
            assert advanced == call('rewind-status') and advanced['valid']
            assert advanced['captures_used'] == root['captures_used'] + 1
            assert advanced['state_bytes_used'] == root['state_bytes_used'] + item['checkpoint']['size']
            if qemu:
                assert item['edge']['outcome'] == 'step' and item['parent'] == root['cursor']
                assert advanced['cursor'] == item['node'] != root['cursor']
                assert advanced['history_id'] == root['history_id'] and advanced['history'] != root['history']
                target = root['nodes'][0]['checkpoint']
            else:
                assert advanced['history'] == root['history'] and advanced['cursor'] == 1
                assert int(item['before_pc']['offset'], 16) == INC_IP
                assert int(item['after_pc']['offset'], 16) == NEXT_IP
                target = item['checkpoint']

            restored = call('rewind', count=1)
            assert restored['rewound_count'] == 1 and restored['target_checkpoint'] == target
            assert restored['restore']['sha256'] == target['sha256']
            assert _cpu(call) == before
            status = call('rewind-status')
            assert status['valid'] and status['cursor'] == root['cursor']
            assert status['captures_used'] == advanced['captures_used']
            assert status['state_bytes_used'] == advanced['state_bytes_used']
            if qemu:
                assert restored['restore']['source_binding_restored']
                assert restored['restore']['capture_epoch'] != launch['process']['capture_epoch']
                assert status['node_ids'] == advanced['node_ids'] and status['host_files_restored'] is False
            else:
                assert status['survives_live_session'] is False and status['disk_restore'] is False
            exit_code = _exit_code(call('run', timeout_ms=10000), qemu=qemu)
            assert exit_code == 37
        finally:
            _end(invoke, run)
        old = request('debug-rewind-status', project=str(database), run=run)
        assert not old['ok'] and FOREIGN_RUN in old['error']['message']
        history, = invoke('debug-runs')['runs']
        assert history['id'] == run and history['ended']
        rows = _artifacts(invoke, run)
        _verify_delivery(rows, accepted)
        state = rows[target['artifact']]
        assert state['kind'] == 'state' and state['sha256'] == target['sha256']
        assert state['size'] == target['size']
    assert source.read_bytes() == PROGRAM
    record_property(role + '_sha256', emulator)
    record_property(role + '_rejected_script_sha256', invalid['sha256'])
    record_property(role + '_accepted_script_sha256', valid['sha256'])
    record_property(role + '_retained_replies', ','.join(retained) or 'none')
    record_property(role + '_captures_after_restore', status['captures_used'])
    return before, after, exit_code


def test_paired_history_script_deadline(tmp_path, workload_runtime, record_property):
    rt = workload_runtime
    tool = os.environ.get('FDISBULL_QEMU_IMG')
    if not tool:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1':
            pytest.fail('Paired history requires FDISBULL_QEMU_IMG')
        pytest.skip('Supply FDISBULL_QEMU_IMG for paired history')
    tool = Path(tool).expanduser().resolve(strict=True)
    disk = prepare_dos_baseline(rt['boot_image'], tmp_path / 'history.img', rt['mcopy'],
                                config=b'SWITCHES=/F\r\n' + BASELINE_CONFIG)
    legacy = dict(backend='dosbox', executable=str(rt['dosbox']))
    native = dict(backend='qemu-dos', executable=str(rt['qemu']), dos_boot_image=str(disk['image']),
                  dos_startup_batch='FDAUTO.BAT', dos_mcopy=str(rt['mcopy']), qemu_transport='pipe',
                  qemu_firmware=str(rt['firmware']), qemu_clock='virtual', qemu_checkpoint_tool=str(tool),
                  boot_timeout_ms=60000)
    right = _exercise(tmp_path / 'native', native, record_property)
    left = _exercise(tmp_path / 'legacy', legacy, record_property)
    assert left == right == ((INC_IP, 0x5678), (NEXT_IP, 0x5679), 37)
    assert digest(rt['boot_image']) == rt['boot_sha256']
    assert digest(disk['image']) == disk['prepared_sha256']
    record_property('program_sha256', SOURCE_HASH)
    record_property('boot_image_sha256', rt['boot_sha256'])
    record_property('prepared_boot_sha256', disk['prepared_sha256'])
    record_property('qemu_img_sha256', digest(tool))
    record_property('guest_exit', left[2])
