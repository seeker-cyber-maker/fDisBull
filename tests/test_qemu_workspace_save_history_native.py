"""Rewind an authored DOS save without rewinding or replaying the host journal."""
from hashlib import sha256

from fdisbull.project import Project
from test_qemu_dos_save_operations_native import _setup
from test_qemu_dos_save_stop_native import _policy_receipt, _runtime
from test_qemu_dos_workspace_native import _launch, _runtime_base, _word
from test_qemu_workspace_history_native import _restore


def _kept_identity(directory):
    target, = directory.iterdir()
    assert target.name == '00000001.SAV' and target.read_bytes() == b'AXZ'
    stat = target.stat()
    return stat.st_dev, stat.st_ino, stat.st_mtime_ns


def _journal(debug, expected):
    status = debug.workspace_provenance_status()
    assert status['policy'] == expected
    assert status['native']['active'] and status['native']['valid']
    stop = status['safe_stop']
    assert stop['acknowledged'] and not stop['enabled'] and not stop['pending']
    return status['native']


def test_rewind_scripted_save_keeps_only_on_explicit_root_run(tmp_path, record_property):
    runtime = _runtime()
    directory, binary, source, marker = _setup(tmp_path, runtime, variant='cycles', kind='com')
    keeps = tmp_path / 'keeps'
    keeps.mkdir()
    with Project.create(tmp_path / 'history.fdb', binary, image='com') as project:
        with _launch(project, runtime, directory) as debug:
            base = _runtime_base(debug)
            policy = debug.workspace_keep_policy('SAVE.DAT', keeps, mode='save', safe_stop=True)
            empty = debug.workspace_provenance_status()['policy']
            assert empty['policy'] == policy['policy']['artifact'] and empty['enabled']
            assert empty['events'] == [] and empty['reservations'] == empty['completed'] == empty['pending'] == 0
            started = debug.rewind_start(max_steps=2, max_bytes=128 * 1024 * 1024, timeout_ms=60000)
            root, = started['nodes']
            assert started['valid'] and started['cursor'] == root['id']
            assert _journal(debug, empty)['event-count'] == 0 and not list(keeps.iterdir())

            # Keep the breakpoint out of both checkpoints. The script crosses
            # both guest flushes, leaving the second version in the private disk.
            point = debug.breakpoint(base + marker['done'])['breakpoint_id']
            route = dict(format='fdisbull-script-1', backend='qemu-dos', steps=[
                dict(op='run', expect='breakpoint', timeout_ms=30000)])
            report = debug.script(route, timeout_ms=60000)
            assert report['ok'] and report['completed_steps'] == 1
            ran = report['steps'][0]['result']
            assert ran['outcome'] == 'breakpoint' and point in ran['session']['stop_reason']['breakpoint_ids']
            assert not ran.get('save_keep') and not ran.get('save_stop')
            debug.delete_breakpoint(point)
            assert _word(debug, base + marker['status']) == 0xbeef
            assert _journal(debug, empty)['phase'] == 'ready' and not list(keeps.iterdir())
            recorded = debug.rewind_record(advance='capture', timeout_ms=60000)
            child = recorded['nodes'][-1]
            assert recorded['captures_used'] == 2 and recorded['cursor'] == child['id']
            assert child['parent'] == root['id'] and child['edge']['kind'] == 'capture'
            assert debug.workspace_read('SAVE.DAT')['data'] == b'AX!'
            assert _journal(debug, empty)['phase'] == 'ready' and not list(keeps.iterdir())

            def restore(history, node, journal):
                reached = _restore(debug, history, node['id'], node['checkpoint']['sha256'])
                assert reached['restore']['guest_create_observer_restored']
                assert reached['restore']['workspace_restored'] and reached['captures_used'] == 2
                native = _journal(debug, journal)
                if node['id'] == root['id']:
                    assert _runtime_base(debug) == base and native['event-count'] == 0
                    assert 'SAVE.DAT' not in {entry['dos_path'] for entry in debug.workspace_files()['entries']}
                else:
                    assert _runtime_base(debug) == base + marker['done'] and native['phase'] == 'ready'
                    assert _word(debug, base + marker['status']) == 0xbeef
                    assert debug.workspace_read('SAVE.DAT')['data'] == b'AX!'
                return reached['history']

            history = restore(recorded['history'], root, empty)
            assert not list(keeps.iterdir())
            kept = _policy_receipt(debug.run(timeout_ms=30000))
            assert kept['outcome'] == 'kept' and kept['policy'] == empty['policy']
            assert kept['export']['durable'] and kept['export']['sha256'] == sha256(b'AXZ').hexdigest()
            assert _runtime_base(debug) == base + marker['first'] - 6
            identity = _kept_identity(keeps)
            journal = debug.workspace_provenance_status()['policy']
            assert journal['reservations'] == journal['completed'] == 1 and journal['pending'] == 0
            reserved, complete = journal['events']
            assert reserved == kept['reservation'] and reserved['sequence'] == 1
            assert complete['action'] == 'complete' and complete['sequence'] == 1
            assert complete['export'] == kept['export']

            # Both nodes predate the keep. Neither restore should replace the
            # physical file, publish the later guest bytes, or reset the journal.
            for node in (child, root):
                history = restore(history, node, journal)
                assert _kept_identity(keeps) == identity
            owner = debug.vm.process
        assert debug.closed and owner.poll() == 0
    assert _kept_identity(keeps) == identity
    assert {p.name: p.read_bytes() for p in directory.iterdir()} == {binary.name: source, 'ORIG.DAT': b'original'}
    record_property('source_sha256', sha256(source).hexdigest())
    record_property('history_nodes', recorded['captures_used'])
    record_property('reservations_before_public_run', empty['reservations'])
    record_property('completed_keeps', journal['completed'])
    record_property('kept_sha256', kept['export']['sha256'])
    record_property('host_file_unchanged_after_rewinds', True)
