"""Two fresh JSON clients per engine, one authored COM and separate serializers."""
from functools import partial
import os

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import BASELINE_CONFIG, digest, prepare_dos_baseline
from test_paired_tracking_lifetime import FOREIGN_RUN, NEXT_IP, PROGRAM, SAVED_IP, SOURCE_HASH
from test_qemu_dos_workloads_native import workload_runtime
from test_qemu_dosbox_parity_native import _exit_code, _ip, _word
from test_qemu_game_cli_native import _end, _server


def _owner(call, qemu):
    if qemu:
        state = call('debug-dos-process')
        assert state['state'] == 'active' and state['source_mapping']['live']
        assert state['source_mapping']['source_sha256'] == SOURCE_HASH
        return state['capture_epoch'], call('debug-registers', view='dos')['session_id']
    tracking = call('debug-tracking')
    assert tracking['state'] == 'qualified-stopped-bindings' and not tracking['closed']
    source, = tracking['sources']
    assert source['identity']['source_sha256'] == SOURCE_HASH
    return source['task'], source['identity']['native_session_id']


def _read(call, static):
    regs = call('debug-registers', view='dos')
    assert regs['cpu_mode'] == 'real' and _word(regs, 'cs') == _word(regs, 'ds')
    image = call('debug-memory', address=hex(static), view='static', length=len(PROGRAM))
    assert bytes.fromhex(image['hex']) == PROGRAM
    return {k: regs[k] for k in ('general', 'segments', 'instruction_pointer', 'flags', 'cpu_mode')}


def _reach(call, static, ip, qemu):
    control = call('debug-breakpoint', address=static + ip - 0x100, view='static')['breakpoint_id']
    result = call('debug-run', timeout_ms=10000)
    assert result['outcome'] == 'breakpoint'
    stop = result['session']['stop_reason']
    if qemu:
        assert stop['breakpoint_ids'] == [control]
    else:
        assert stop['breakpoint_id'] == control
    call('debug-delete-breakpoint', breakpoint_id=control)
    regs = _read(call, static)
    assert _ip(regs) == ip and _word(regs, 'eax') == 0x1234
    if ip == NEXT_IP:
        assert _word(regs, 'ebx') == 0x5679
    return regs


def _finish(call, qemu, cpu):
    result = call('debug-run', timeout_ms=10000)
    assert _exit_code(result, qemu=qemu) == 37
    if qemu:
        assert result['process']['termination']['psp_segment'] == _word(cpu, 'cs')
    else:
        assert int(result['session']['stop_reason']['guest_exit']['psp'], 16) == _word(cpu, 'cs')
    return _word(cpu, 'eax'), _word(cpu, 'ebx'), 37


def _launch(invoke, options):
    launch = invoke('debug-launch', **options)
    mapping = launch['mapping']
    assert mapping['source_sha256'] == SOURCE_HASH
    actual = (mapping['runtime_inputs']['qemu_image']['sha256'] if options['backend'] == 'qemu-dos'
              else mapping['emulator_sha256'])
    assert actual == digest(options['executable'])
    return launch['run'], partial(invoke, run=launch['run'])


def _save(database, root, static, options):
    qemu = options['backend'] == 'qemu-dos'
    suffix = '.qcow2' if qemu else '.sav'
    with _server(database, root / 'producer.log', []) as (invoke, _):
        run, call = _launch(invoke, options)
        try:
            before = _reach(call, static, SAVED_IP, qemu)
            owner = _owner(call, qemu)
            first = call('debug-save-state', name='before-bx' + suffix)
            assert _read(call, static) == before and _owner(call, qemu) == owner
            after = _reach(call, static, NEXT_IP, qemu)
            second = call('debug-save-anchor-stone', name='after-inc' + suffix)
            assert _read(call, static) == after and _owner(call, qemu) == owner
            assert first['artifact'] != second['artifact'] and first['sha256'] != second['sha256']
            for saved in (first, second):
                assert saved['kind'] == 'state' and saved['run'] == run
                meta = saved['metadata']
                assert meta['source_sha256'] == SOURCE_HASH
                if qemu:
                    assert meta['format'] == 'fdisbull-qemu-dos-process-qcow2-v2'
                    assert meta['origin_run'] == run and meta['host_files_restored'] is False
                else:
                    assert meta['format'] == 'dosbox-x-native' and meta['disk_restore'] is False
                    assert meta['dos_process_identity']['sha256'] == saved['sha256']
            expected = _finish(call, qemu, after)
        finally:
            _end(invoke, run)
    return dict(run=run, owner=owner, records=(first, second), before=before, after=after, expected=expected)


def _resume(database, root, static, options, saved, foreign):
    qemu = options['backend'] == 'qemu-dos'
    with _server(database, root / 'receiver.log', []) as (invoke, request):
        stale = request('debug-status', project=str(database), run=saved['run'])
        assert not stale['ok'] and FOREIGN_RUN in stale['error']['message']
        for item in saved['records']:
            info = invoke('debug-state-info', artifact=item['artifact'])
            assert info['sha256'] == item['sha256'] and info['size'] == item['size']
        run, call = _launch(invoke, options)
        try:
            assert run != saved['run']
            initial = _read(call, static)
            assert _ip(initial) == 0x100
            owner = _owner(call, qemu)
            # DOSBox-X numbers its sessions locally. A new producer process
            # may start at the same number, but its project task must be new.
            assert all(owner) and owner[0] != saved['owner'][0]
            if qemu:
                assert owner[1] != saved['owner'][1]
            # Both artifacts are real states in the same source/version. A
            # refusal based on a missing artifact would not exercise this guard.
            invalid = request('debug-load-state', project=str(database), run=run,
                              artifact=foreign['records'][0]['artifact'])
            message = ('DOSBox native state cannot be loaded as a QEMU DOS process checkpoint'
                       if qemu else 'QEMU native state cannot be loaded into DOSBox')
            assert not invalid['ok'] and message in invalid['error']['message']
            assert _read(call, static) == initial and _owner(call, qemu) == owner

            # Load the later state first, then the earlier one. Both operations
            # have a distinct observable preimage before the ordinary replay.
            owners = {owner, saved['owner']}
            for epoch, (method, item, wanted) in enumerate((
                    ('debug-load-state', saved['records'][1], saved['after']),
                    ('debug-load-anchor-stone', saved['records'][0], saved['before'])), 1):
                restored = call(method, artifact=item['artifact'])
                assert restored['artifact'] == item['artifact'] and restored['sha256'] == item['sha256']
                assert _read(call, static) == wanted
                fresh = _owner(call, qemu)
                assert all(fresh) and fresh[0] not in {old[0] for old in owners}
                owners.add(fresh)
                if qemu:
                    assert restored['origin_run'] == saved['run'] and restored['source_binding_restored']
                    assert not restored['host_files_restored'] and restored['capture_epoch'] == fresh[0]
                    assert restored['checkpoint_epoch'] == epoch
                    assert len({old[1] for old in owners}) == len(owners)
                else:
                    assert restored['dos_process_identity_bound'] is True
                    assert fresh[1] == owner[1]
                    assert restored['intervention']['host_files_restored'] is False

            replay = _reach(call, static, NEXT_IP, qemu)
            assert replay == saved['after']
            result = _finish(call, qemu, replay)
            assert result == saved['expected']
        finally:
            _end(invoke, run)
    return result, run, owners


def test_paired_track_cold_json_checkpoint_aliases(tmp_path, workload_runtime, monkeypatch, record_property):
    rt = workload_runtime
    tool = os.environ.get('FDISBULL_QEMU_IMG')
    if not tool:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1':
            pytest.fail('Cold JSON checkpoints require FDISBULL_QEMU_IMG')
        pytest.skip('Select FDISBULL_QEMU_IMG for paired cold checkpoints')
    monkeypatch.setenv('FDISBULL_TARGET_STORE', str(tmp_path / 'objects'))
    disk = prepare_dos_baseline(rt['boot_image'], tmp_path / 'baseline.img', rt['mcopy'],
                                config=b'SWITCHES=/F\r\n' + BASELINE_CONFIG)
    game = tmp_path / 'game'
    game.mkdir()
    source = game / 'TRACK.COM'
    source.write_bytes(PROGRAM)
    database = tmp_path / 'client.fdb'
    with Project.create(database, source, image='com') as project:
        project.analyze(max_instructions=64)
        static = project.regions(1)[0].start

    configs = dict(dosbox=dict(backend='dosbox', executable=str(rt['dosbox'])),
                   qemu=dict(backend='qemu-dos', executable=str(rt['qemu']), dos_boot_image=str(disk['image']),
                             dos_startup_batch='FDAUTO.BAT', dos_mcopy=str(rt['mcopy']), qemu_transport='pipe',
                             qemu_firmware=str(rt['firmware']), qemu_clock='virtual', qemu_checkpoint_tool=tool,
                             boot_timeout_ms=60000))
    produced = {}
    for role, options in configs.items():
        (tmp_path / role).mkdir()
        options['game_dir'] = str(game)
        produced[role] = _save(database, tmp_path / role, static, options)
        record_property(role + '_executable_sha256', digest(options['executable']))
        for name, item in zip(('state', 'anchor'), produced[role]['records'], strict=True):
            record_property(role + '_' + name + '_sha256', item['sha256'])
    runs = {record['run'] for record in produced.values()}
    results = []
    for role, other in (('dosbox', 'qemu'), ('qemu', 'dosbox')):
        result, run, owners = _resume(database, tmp_path / role, static, configs[role],
                                      produced[role], produced[other])
        assert run not in runs and len(owners) == 4
        runs.add(run)
        results.append(result)
        if role == 'dosbox':
            with Project(database) as reopened:
                tasks = [reopened.runtime_mappings(task)['task'] for task, _ in owners]
                assert len({task['capture_epoch'] for task in tasks}) == 4
                assert all(task['ended'] is not None for task in tasks)
    assert results[0] == results[1] == (0x1234, 0x5679, 37)
    with Project(database) as reopened:
        history = reopened.debug_runs()['runs']
        assert len(history) == 4 and {row['id'] for row in history} == runs and all(row['ended'] for row in history)
    assert list(game.iterdir()) == [source] and digest(source) == SOURCE_HASH
    assert digest(disk['image']) == disk['prepared_sha256'] and digest(rt['boot_image']) == rt['boot_sha256']
    record_property('source_sha256', SOURCE_HASH)
    record_property('boot_sha256', rt['boot_sha256'])
    record_property('prepared_sha256', disk['prepared_sha256'])
    record_property('cross_backend_refusals', len(results))
    record_property('exit_code', results[0][-1])
