"""A real JSON server keeps one authorized revision of an authored DOS save."""
from hashlib import sha256

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import digest
from test_qemu_dos_save_operations_native import _setup
from test_qemu_dos_save_stop_native import _number, _policy_receipt, _runtime
from test_qemu_game_cli_native import _end, _server


def _witness(status, *, reopened=False):
    """Check the COM's accepted write stream separately from its final disk bytes."""
    native = status['native']
    assert native['api-version'] == 2 and native['operation-policy'] == 'save-v2'
    assert native['active'] and native['valid'] and native['phase'] == 'ready'
    assert not native['pending'] and not native['file-open'] and not native['initial-exists']
    assert native['dos-path'] == native['current-path'] == r'D:\SAVE.DAT'
    assert all(native[key] for key in ('create-seen', 'commit-seen', 'close-seen', 'flush-seen'))
    assert native['final-exists'] and native['final-size'] == native['file-offset'] == 3
    functions = [0x3c, 0x40, 0x42, 0x40, 0x42, 0x40, 0x42, 0x40, 0x68, 0x3e, 0x0d]
    seeks = [(0, 1, 1), (1, -1, 2), (2, -1, 3)]
    writes = [(4, 0, 4, 4), (2, 1, 3, 4), (1, 2, 3, 4), (0, 3, 3, 3)]
    stream = b'ABCDXYZ'
    if reopened:
        functions += [0x3d, 0x42, 0x40, 0x68, 0x3e, 0x0d]
        seeks.append((2, -1, 2))
        writes.append((1, 2, 3, 3))
        stream += b'!'
    events = native['events']
    assert native['event-count'] == len(functions)
    assert [e['function'] for e in events] == functions
    assert [(e['mode'], e['seek-offset'], e['offset-after'])
            for e in events if e['function'] == 0x42] == seeks
    accepted = [e for e in events if e['function'] == 0x40]
    assert native['write-count'] == len(accepted) == len(writes)
    assert all(not e['carry'] and e['requested'] == e['accepted'] == e['ax'] for e in accepted)
    assert [(e['accepted'], e['offset-before'], e['offset-after'], e['size-after'])
            for e in accepted] == writes
    assert native['bytes-written'] == len(stream)
    assert native['payload-sha256'] == sha256(stream).hexdigest()


def _park(call, address):
    point = call('debug-breakpoint', address=hex(address))['breakpoint_id']
    result = call('debug-run', timeout_ms=30000)
    assert result['outcome'] == 'breakpoint' and not result.get('save_keep')
    assert result['session']['stop_reason']['breakpoint_ids'] == [point]
    call('debug-delete-breakpoint', breakpoint_id=point)
    assert _number(call('debug-registers')['linear_pc']) == address


@pytest.mark.parametrize('route', ['proof', 'policy'])
def test_json_witnessed_save_publishes_only_authorized_revision(tmp_path, record_property, route):
    runtime = _runtime()
    directory, binary, source, marker = _setup(tmp_path, runtime)
    database = tmp_path / 'save.fdb'
    with Project.create(database, binary, image='com'):
        pass
    keeps = tmp_path / 'keeps'
    keeps.mkdir()
    expected = b'AXZ' if route == 'proof' else b'AX!'
    destination = keeps / ('MANUAL.SAV' if route == 'proof' else '00000001.SAV')
    source_hash = sha256(source).hexdigest()
    emulator_hash = digest(runtime['qemu'])
    options = dict(backend='qemu-dos', executable=runtime['qemu'], game_dir=str(directory),
                   freedos_runtime=runtime['FDISBULL_FREEDOS_RUNTIME'],
                   dos_mcopy=runtime['FDISBULL_QEMU_DOS_MCOPY'], qemu_transport='pipe',
                   qemu_firmware=runtime['FDISBULL_QEMU_DOS_FIRMWARE'],
                   qemu_checkpoint_tool=runtime['FDISBULL_QEMU_IMG'], boot_timeout_ms=60000)
    with _server(database, tmp_path / 'server.log', []) as (invoke, request):
        launch = invoke('debug-launch', **options)
        run = launch['run']

        def call(method, **params):
            return invoke(method, run=run, **params)

        try:
            assert launch['mapping']['backend'] == 'qemu-dos'
            assert launch['mapping']['capabilities']['dos_save_operations']
            base = _number(call('debug-registers')['linear_pc'])
            if route == 'proof':
                armed = call('debug-workspace-provenance-start', path='SAVE.DAT', mode='save')
                assert armed['policy'] is None
            else:
                assert launch['mapping']['capabilities']['dos_save_safe_stop']
                armed = call('debug-workspace-keep-policy', path='SAVE.DAT', directory=str(keeps),
                             mode='save', safe_stop=True)
                policy = armed['policy']['artifact']
                off = call('debug-workspace-keep-policy-enabled', policy=policy, enabled=False)
                assert not off['enabled'] and off['reservations'] == off['completed'] == off['pending'] == 0
            assert armed['native']['active'] and armed['native']['event-count'] == 0
            _park(call, base + marker['first'])
            first = call('debug-workspace-provenance-status')
            _witness(first)
            assert not list(keeps.iterdir()) and not (directory / 'SAVE.DAT').exists()

            if route == 'proof':
                proof = call('debug-workspace-provenance-capture')
                assert proof['run'] == run and proof['version'] == launch['version']
                assert proof['format'] == 'fdisbull-dos-save-operations-1'
                assert proof['payload_size'] == 3 and proof['payload_sha256'] == sha256(expected).hexdigest()
                proof_id = proof['artifact']
                reference = dict(artifact=proof_id, sha256=proof['sha256'])
                params = dict(path='SAVE.DAT', new_destination=str(destination), generation=proof['generation'])
                assert not list(keeps.iterdir())
                rejected = request('debug-workspace-keep', project=str(database), run=run, **params,
                                   provenance=dict(reference, sha256='0' * 64))
                assert not rejected['ok'] and 'reference hash differs' in rejected['error']['message']
                assert not list(keeps.iterdir())
                exported = call('debug-workspace-keep', **params, provenance=reference)
                assert exported['guest_create_provenance'] and exported['provenance'] == reference
                assert exported['generation'] == proof['generation']
            else:
                assert first['policy'] == off and first['safe_stop']['state'] == 'idle'
                on = call('debug-workspace-keep-policy-enabled', policy=policy, enabled=True)
                assert on['enabled'] and on['reservations'] == 0 and not list(keeps.iterdir())
                second = call('debug-run', timeout_ms=30000)
                kept = _policy_receipt(second)
                assert kept['policy'] == policy and kept['outcome'] == 'kept'
                observed = call('debug-workspace-provenance-status')
                _witness(observed, reopened=True)
                stop = observed['safe_stop']
                assert stop['acknowledged'] and not stop['pending'] and not stop['enabled']
                assert stop['sequence'] == 1 and stop['state'] == 'consumed'
                journal = observed['policy']
                assert journal['reservations'] == journal['completed'] == 1 and journal['pending'] == 0
                reserve, complete = journal['events'][-2:]
                assert reserve == kept['reservation'] and reserve['sequence'] == 1
                assert complete['action'] == 'complete' and complete['sequence'] == 1
                proof_id = reserve['provenance']
                exported = kept['export']
                assert complete['export'] == exported and exported['generation'] == reserve['generation']
                before = destination.stat()
                duplicate = call('debug-workspace-seal')['keep_policy']
                assert duplicate['outcome'] == 'already-kept' and duplicate['policy'] == policy
                assert call('debug-workspace-provenance-status')['policy'] == journal
                after = destination.stat()
                assert (before.st_ino, before.st_mtime_ns) == (after.st_ino, after.st_mtime_ns)

            assert exported['durable'] and exported['destination'] == str(destination)
            assert exported['size'] == len(expected) and exported['sha256'] == sha256(expected).hexdigest()
            assert list(keeps.iterdir()) == [destination] and destination.read_bytes() == expected
            stopped = call('debug-workspace-provenance-stop')
            assert not stopped['native']['active']
            if route == 'policy':
                assert not stopped['policy']['enabled'] and stopped['policy']['pending'] == 0
            pc = call('debug-registers')['linear_pc']
            late = request('debug-workspace-provenance-start', project=str(database), run=run,
                           path='LATE.DAT', mode='save')
            assert not late['ok'] and 'original verified entry boundary' in late['error']['message']
            assert call('debug-registers')['linear_pc'] == pc
            after = call('debug-workspace-provenance-status')
            assert not after['native']['active'] and after.get('policy') == stopped.get('policy')
            assert list(keeps.iterdir()) == [destination] and destination.read_bytes() == expected
            record_property('late_arm_refused', 1)
            _park(call, base + marker['done'])
            status = call('debug-memory', address=hex(base + marker['status']), length=2, space='physical')
            assert int.from_bytes(bytes.fromhex(status['hex']), 'little') == 0xbeef
            end = call('debug-run', timeout_ms=10000)
            assert end['outcome'] == 'guest_exit' and end['process']['termination']['code'] == 0x2a
        finally:
            _end(invoke, run)

        history, = invoke('debug-runs')['runs']
        assert history['id'] == run and history['ended']
        assert history['metadata']['source_sha256'] == source_hash
        assert history['metadata']['runtime_inputs']['qemu']['sha256'] == emulator_hash
        artifacts = invoke('debug-artifacts', run=run)['artifacts']
        assert all(item['run'] == run for item in artifacts)
        assert [item['id'] for item in artifacts if item['kind'] == 'workspace-export-receipt'] == [
            exported['artifact']]
        assert any(item['id'] == proof_id and item['kind'] == 'workspace-guest-create-provenance'
                   and item['metadata']['generation'] == exported['generation'] for item in artifacts)
        assert sum(item['kind'] == 'workspace-save-witness-record' for item in artifacts) == 1
    assert {p.name: p.read_bytes() for p in directory.iterdir()} == {binary.name: source, 'ORIG.DAT': b'original'}
    assert list(keeps.iterdir()) == [destination] and destination.read_bytes() == expected
    record_property('source_sha256', source_hash)
    record_property('qemu_sha256', emulator_hash)
    record_property('save_route', route)
    record_property('save_events', (first if route == 'proof' else observed)['native']['event-count'])
    record_property('kept_sha256', exported['sha256'])
    record_property('guest_exit_code', end['process']['termination']['code'])
