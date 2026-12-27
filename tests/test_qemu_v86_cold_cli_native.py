"""Two paged DOS profiles cannot adopt one another's owned machine checkpoint."""
from hashlib import sha256
import json

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import com_exit, digest
from test_qemu_dos_process_native import process_runtime
from test_qemu_game_cli_native import _end, _server
from test_qemu_jemmex_native import jemmex_exec
from test_qemu_qemm_native import qemm_disk, qemm_exec


def _start(invoke, directory, runtime):
    executable, options = runtime
    run = invoke('debug-launch', executable=executable, game_dir=str(directory), **options)['run']
    process = invoke('debug-dos-process', run=run)
    assert process['state'] == 'active' and process['v86_context']['cpu_mode'] == 'v86'
    assert not process['source_mapping']['live']
    return run, process


def _finish(invoke, run):
    result = invoke('debug-run', run=run, timeout_ms=10000)
    assert result['outcome'] == 'guest_exit' and result['process']['termination']['code'] == 37
    _end(invoke, run)


@pytest.mark.parametrize('origin', ['jemmex', 'qemm'])
def test_fresh_server_refuses_other_dos_manager_then_restores_own(
        tmp_path, qemm_exec, jemmex_exec, record_property, origin):
    source = tmp_path / 'ENTRY.COM'
    code = com_exit(37)
    source.write_bytes(code)
    database = tmp_path / 'entry.fdb'
    with Project.create(database, source, image='com'):
        pass
    selected, other = (jemmex_exec, qemm_exec) if origin == 'jemmex' else (qemm_exec, jemmex_exec)
    retained = []
    with _server(database, tmp_path / 'writer.log', retained) as (invoke, _):
        original, active = _start(invoke, tmp_path, selected)
        checkpoint = invoke('debug-save-machine-state', run=original, name='application.qcow2')
        assert checkpoint['artifact'] and len(checkpoint['sha256']) == 64
        _finish(invoke, original)

    with _server(database, tmp_path / 'reader.log', retained) as (invoke, request):
        foreign, untouched = _start(invoke, tmp_path, other)
        assert untouched['v86_context']['profile_sha256'] != active['v86_context']['profile_sha256']
        rejected = request('debug-load-machine-state', project=str(database), run=foreign,
                           artifact=checkpoint['artifact'])
        assert rejected['ok'] is False and 'runtime identity differs' in json.dumps(rejected['error'])
        assert invoke('debug-dos-process', run=foreign) == untouched
        _finish(invoke, foreign)

        current, before = _start(invoke, tmp_path, selected)
        assert len({original, foreign, current}) == 3
        restored = invoke('debug-load-machine-state', run=current, artifact=checkpoint['artifact'])
        assert restored['machine_state_restored'] and not restored['source_binding_restored']
        after = invoke('debug-dos-process', run=current)
        assert after['state'] == 'active' and not after['source_mapping']['live']
        assert after['v86_context'] == active['v86_context']
        assert after['capture_epoch'] not in (before['capture_epoch'], active['capture_epoch'])
        _finish(invoke, current)
        history = invoke('debug-runs')
        assert not history['live_state_verified']
        assert {row['id'] for row in history['runs']} == {original, foreign, current}
        assert all(row['ended'] for row in history['runs'])
    assert digest(source) == sha256(code).hexdigest()
    record_property('origin_manager', origin)
    record_property('selected_profile_sha256', active['v86_context']['profile_sha256'])
    record_property('other_profile_sha256', untouched['v86_context']['profile_sha256'])
    record_property('checkpoint_sha256', checkpoint['sha256'])
    record_property('child_sha256', digest(source))
    record_property('foreign_refused_before_epoch_change', 'yes')
    record_property('public_runs_ended', 3)
    record_property('application_exit', 37)
