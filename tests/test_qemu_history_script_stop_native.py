"""A checkpointable operator stop interrupts a saved QEMU history script."""
from hashlib import sha256
import json

from fdisbull.project import Project
from support.dos_process_fixture import BASELINE_CONFIG, digest, prepare_dos_baseline
from test_paired_history_deadline_native import INC_IP, MAX_BYTES, _artifacts, _cpu, _verify_delivery
from test_paired_tracking_lifetime import FOREIGN_RUN, NEXT_IP, PROGRAM, SOURCE_HASH
from test_qemu_dos_le_checkpoint_native import _checkpoint_tool
from test_qemu_dos_workloads_native import _workload_inputs
from test_qemu_dosbox_parity_native import _exit_code, _ip, _word
from test_qemu_game_cli_native import _end, _server


def test_saved_history_interval_retains_operator_stop(tmp_path, record_property):
    rt = _workload_inputs(paired=False)
    tool = _checkpoint_tool()
    disk = prepare_dos_baseline(rt['boot_image'], tmp_path / 'history.img', rt['mcopy'],
                                config=b'SWITCHES=/F\r\n' + BASELINE_CONFIG)
    game = tmp_path / 'game'
    game.mkdir()
    binary = game / 'TRACK.COM'
    binary.write_bytes(PROGRAM)
    database = tmp_path / 'history.fdb'
    with Project.create(database, binary, image='com') as project:
        project.analyze(max_instructions=64)
        static = project.regions(1)[0].start
    options = dict(backend='qemu-dos', executable=str(rt['qemu']), game_dir=str(game),
                   dos_boot_image=str(disk['image']), dos_startup_batch='FDAUTO.BAT',
                   dos_mcopy=str(rt['mcopy']), qemu_transport='pipe', qemu_firmware=str(rt['firmware']),
                   qemu_checkpoint_tool=str(tool), qemu_clock='virtual', boot_timeout_ms=60000)
    script = dict(format='fdisbull-script-1', backend='qemu-dos', steps=[
        dict(op='rewind-record', count=1, timeout_ms=60000),
        dict(op='run', expect='guest_exit', timeout_ms=10000),
    ])
    script_hash = sha256(json.dumps(script, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    emulator = digest(rt['qemu'])
    retained = []
    with _server(database, tmp_path / 'server.log', retained) as (invoke, request):
        saved = invoke('debug-save-script', name='record-then-run.json', script=script)
        assert saved['sha256'] == script_hash
        launch = invoke('debug-launch', **options)
        run = launch['run']

        def call(method, **params):
            return invoke('debug-' + method, run=run, **params)

        try:
            assert launch['mapping']['backend'] == 'qemu-dos'
            assert launch['mapping']['source_sha256'] == SOURCE_HASH
            assert launch['mapping']['runtime_inputs']['qemu_image']['sha256'] == emulator
            setup = call('breakpoint', address=static + INC_IP - 0x100, view='static')['breakpoint_id']
            arrived = call('run', timeout_ms=10000)
            assert arrived['outcome'] == 'breakpoint'
            assert arrived['session']['stop_reason']['breakpoint_ids'] == [setup]
            call('delete-breakpoint', breakpoint_id=setup)
            assert _cpu(call) == (INC_IP, 0x5678)
            destination = _word(call('registers', view='dos'), 'cs') * 16 + NEXT_IP
            # Install before recording. Changing controls later would invalidate the cursor.
            user = call('breakpoint', address=static + NEXT_IP - 0x100, view='static')['breakpoint_id']
            root = call('rewind-start', max_steps=4, max_bytes=MAX_BYTES)
            first, = root['nodes']
            assert root['valid'] and root['cursor'] == first['id']
            assert call('rewind-status') == root

            report = call('script', script_id=saved['script_id'], timeout_ms=60000)
            assert report['run'] == run and report['script_sha256'] == script_hash
            assert not report['ok'] and report['requested_steps'] == 2 and report['completed_steps'] == 0
            failed, = report['steps']
            assert not failed['ok'] and failed['error'] == report['error']
            assert failed['index'] == 0 and failed['op'] == 'rewind-record'
            history = failed['result']
            # One retained interval does not imply a completed script operation.
            assert history['requested_count'] == history['recorded_count'] == 1
            record, = history['records']
            edge = record['edge']
            assert edge['kind'] == 'stopped' and edge['outcome'] == 'breakpoint'
            assert edge['completed_instruction'] is None
            stop = edge['stop']
            reason = stop['session']['stop_reason']
            assert stop['outcome'] == reason['kind'] == 'breakpoint' and not stop['timed_out']
            assert reason['breakpoint_ids'] == [user]
            assert int(reason['address'], 16) == int(stop['registers']['linear_pc'], 16) == destination
            assert _ip(stop['registers']) == NEXT_IP and _word(stop['registers'], 'bx', 'ebx', 'rbx') == 0x5679
            assert _cpu(call) == (NEXT_IP, 0x5679)
            live = call('rewind-status')
            assert live['valid'] and live['pending'] is None and live['captures_used'] == 2
            assert live['history_id'] == root['history_id'] and live['history'] == history['history']
            assert live['cursor'] == history['cursor'] == record['node']
            original, stopped = live['nodes']
            assert original == first and stopped['parent'] == record['parent'] == first['id']
            assert stopped['id'] == record['node'] and stopped['edge'] == edge
            assert stopped['checkpoint'] == record['checkpoint']
            assert live['state_bytes_used'] == sum(node['checkpoint']['size'] for node in live['nodes'])

            # Only a new explicit command may leave this stop.
            rewind = call('rewind', history=live['history'], node=first['id'], timeout_ms=60000)
            assert rewind['target_node'] == first['id'] and rewind['target_checkpoint'] == first['checkpoint']
            restored = rewind['restore']
            assert restored['source_binding_restored'] and restored['sha256'] == first['checkpoint']['sha256']
            assert restored['capture_epoch'] != launch['process']['capture_epoch']
            assert _cpu(call) == (INC_IP, 0x5678)
            status = call('rewind-status')
            assert status['valid'] and status['cursor'] == first['id'] and status['nodes'] == live['nodes']
            rebound = restored['controls']['breakpoints'][user]
            call('delete-breakpoint', breakpoint_id=rebound)
            exit_code = _exit_code(call('run', timeout_ms=10000), qemu=True)
            assert exit_code == 37
        finally:
            _end(invoke, run)
        old = request('debug-rewind-status', project=str(database), run=run)
        assert not old['ok'] and FOREIGN_RUN in old['error']['message']
        owner, = invoke('debug-runs')['runs']
        assert owner['id'] == run and owner['ended']
        rows = _artifacts(invoke, run)
        _verify_delivery(rows, report)
        assert rows[live['history']]['kind'] == 'rewind-history'
        checkpoint = stopped['checkpoint']
        info = invoke('debug-state-info', artifact=checkpoint['artifact'])
        assert info['sha256'] == checkpoint['sha256'] and info['size'] == checkpoint['size']
        assert info['metadata']['origin_run'] == run and info['metadata']['source_sha256'] == SOURCE_HASH
    assert binary.read_bytes() == PROGRAM
    assert digest(rt['boot_image']) == rt['boot_sha256'] and digest(disk['image']) == disk['prepared_sha256']
    record_property('program_sha256', SOURCE_HASH)
    record_property('qemu_sha256', emulator)
    record_property('qemu_img_sha256', digest(tool))
    record_property('script_sha256', script_hash)
    record_property('history_stop', edge['outcome'])
    record_property('history_nodes', live['captures_used'])
    record_property('completed_steps', report['completed_steps'])
    record_property('retained_replies', ','.join(retained) or 'none')
    record_property('guest_exit', exit_code)
