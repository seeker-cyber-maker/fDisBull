"""Cold Snake turn continuation through QEMU state RPC and an independent DOSBox-X save."""
import hashlib
import json
import os
from pathlib import Path
import signal
import sys

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import digest
from support.native_cold_process import run_owned_cold, terminate_as_exception
from support.qemu_child_python import child_pythonpath, package_files
from test_dos_fallback_rehearsal_native import _idle_keyboard, _runtime
from test_dos_game_fallback_native import _wrong_format
from test_dos_workload_fallback_native import _finish_game, _play_to_save, _rendered, _state
from test_qemu_dos_workloads_native import (
    SNAKE, SNAKE_SHA, _advance, _launch, _physical, _read, _snake_state, _tree,
)


def _launch_game(project, tmp, runtime, engine):
    root = tmp / 'play'
    directory = root / 'GAMES' / 'SNAKE'
    if engine == 'qemu':
        return _launch(project, directory, runtime, qemu=True, workspace_root=root)
    return project.debugger(str(runtime['dosbox']), directory, backend='dosbox')


def _component_hash(root):
    # Record the components used by the directory launch, including firmware.
    root = Path(root).expanduser().resolve(strict=True)
    assert root.is_dir() and not any(p.is_symlink() for p in root.rglob('*'))
    files = _tree(root)
    assert files
    return hashlib.sha256(json.dumps(files, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _pins(runtime):
    hashes = {name: digest(runtime[name]) for name in ('qemu', 'dosbox', 'qemu_img', 'boot_image', 'mcopy')}
    hashes['freedos'] = _component_hash(os.environ['FDISBULL_FREEDOS_RUNTIME'])
    hashes['firmware'] = _component_hash(runtime['firmware'])
    return hashes


def _display(project, debug, tmp, name):
    size, rgb = _rendered(project, debug, tmp, name)
    return dict(size=list(size), rgb_sha256=rgb)


def _keys(debug, qemu):
    # Snake DGROUP key_events. A queued turn is already in application RAM.
    return int.from_bytes(_read(debug, 0x7a0 + 0x4c0, 2, qemu=qemu), 'little')


def _save(tmp, runtime, engine):
    qemu = engine == 'qemu'
    with Project(tmp / 'snake.fdb') as project, _launch_game(project, tmp, runtime, engine) as debug:
        owner = debug.vm.process if qemu else debug.rpc.process
        before = _play_to_save(debug, True, qemu)
        keys = _keys(debug, qemu)
        assert keys == 5
        rendered = _display(project, debug, tmp, engine + '-saved')
        if qemu:
            sid = debug.session_id
            reply = debug.call('state.save', dict(session_id=sid, name='turn.qcow2'))
            assert reply['completed'] and reply['storage'] == 'project-artifact'
            assert reply['session_id'] == debug.session_id == sid
            saved = reply['native_result']
            assert saved['metadata']['format'] == 'fdisbull-qemu-dos-workspace-qcow2-v1'
            assert (reply['artifact'], reply['sha256']) == (saved['artifact'], saved['sha256'])
        else:
            saved = debug.save_state(name='turn.sav')
            assert saved['metadata']['format'] == 'dosbox-x-native'
        assert _state(debug, True, qemu) == before and _keys(debug, qemu) == keys
        future = _finish_game(debug, True, qemu)
        record = dict(run=debug.run_id, artifact=saved['artifact'], sha256=saved['sha256'],
                      before=before, keys=keys, rendered=rendered, future=future)
    assert owner.poll() == 0
    return record


def _cold(tmp, engine):
    assert __debug__
    runtime = _runtime()
    request = json.loads((tmp / 'restore.json').read_text())
    assert request['packages'] == package_files() and request['pins'] == _pins(runtime)
    assert request['parent'] != os.getpid()
    own = request[engine]
    qemu = engine == 'qemu'
    foreign = request['dosbox' if qemu else 'qemu']['artifact']
    assert _tree(tmp / 'play') == request['tree']
    with Project(tmp / 'snake.fdb') as project, _launch_game(project, tmp, runtime, engine) as debug:
        assert debug.run_id != own['run']
        if qemu:
            first, sid = debug.vm.process, debug.session_id
            epoch = debug.dos_process_info()['capture_epoch']
            with pytest.raises(ValueError, match='full QEMU'):
                debug.call('state.load', dict(session_id=sid, artifact=foreign))
            assert debug.vm.process is first and first.poll() is None
            assert debug.session_id == sid and debug.dos_process_info()['capture_epoch'] == epoch
            reply = debug.call('state.load', dict(session_id=sid, artifact=own['artifact'],
                                                  sha256=own['sha256']))
            owner = debug.vm.process
            assert owner is not first and first.poll() == 0 and owner.poll() is None
            assert reply['completed'] and reply['source_binding_restored']
            assert reply['host_files_restored'] is False and reply['previous_session_id'] == sid
            assert reply['session_id'] == debug.session_id != sid
            assert reply['artifact'] == own['artifact'] and reply['sha256'] == own['sha256']
            result = reply['native_result']
            assert result['origin_run'] == own['run']
            assert result['capture_epoch'] == debug.dos_process_info()['capture_epoch'] != epoch
            with pytest.raises(ValueError, match='session_id'):
                debug.call('state.load', dict(session_id=sid, artifact=own['artifact']))
            assert debug.vm.process is owner and owner.poll() is None
        else:
            owner = debug.rpc.process
            _wrong_format(project, debug, owner, foreign, 'QEMU native state')
            # The reference recipient must already have a Mode 13h mapping.
            _advance(debug, qemu=False, milliseconds=300)
            assert _physical(debug, 0x449, 1, qemu=False) == b'\x13'
            assert _snake_state(debug, qemu=False)['tick_count'] == 0
            assert debug.load_state(own['artifact'])['sha256'] == own['sha256']
        _idle_keyboard(debug, 'qemu-dos' if qemu else 'dosbox')
        assert _state(debug, True, qemu) == own['before']
        assert _keys(debug, qemu) == own['keys']
        if not qemu:
            _advance(debug, qemu=False, milliseconds=40)
        assert _display(project, debug, tmp, engine + '-restored') == own['rendered']
        assert _state(debug, True, qemu) == own['before'] and _keys(debug, qemu) == own['keys']
        # The only new gameplay key is N. Up must already be queued.
        assert _finish_game(debug, True, qemu) == own['future']
    assert owner.poll() == 0 and _tree(tmp / 'play') == request['tree']
    assert _pins(runtime) == request['pins']


def test_paired_snake_cold_checkpoint_rpc(tmp_path, record_property):
    if not __debug__:
        pytest.fail('The native checkpoint comparison requires enabled assertions')
    runtime = _runtime()
    if not os.environ.get('FDISBULL_FREEDOS_RUNTIME'):
        pytest.fail('The Snake checkpoint client comparison requires the FreeDOS component')
    assert digest(SNAKE) == SNAKE_SHA
    root = tmp_path / 'play'
    directory = root / 'GAMES' / 'SNAKE'
    directory.mkdir(parents=True)
    source = directory / SNAKE.name
    source.write_bytes(SNAKE.read_bytes())
    with Project.create(tmp_path / 'snake.fdb', source, image='mz') as project:
        project.analyze(max_instructions=6000)
    request = dict(parent=os.getpid(), packages=package_files(), pins=_pins(runtime), tree=_tree(root))
    engines = ('dosbox', 'qemu')
    for engine in engines:
        request[engine] = _save(tmp_path, runtime, engine)
        assert _tree(root) == request['tree'] and _pins(runtime) == request['pins']
    for phase in ('before', 'future'):
        a, b = (request[e][phase] for e in engines)
        assert a['state'] == b['state'] and a['game_sha256'] == b['game_sha256']
    # Only the isolated local child receives project identifiers and package paths.
    with (tmp_path / 'restore.json').open('x') as target:
        json.dump(request, target, allow_nan=False)
    script = Path(__file__).resolve()
    env = dict(os.environ, PYTHONPATH=child_pythonpath(script.parent), PYTHONNOUSERSITE='1')
    for key in ('FDISBULL_DOSBOX', 'FDISBULL_QEMU_DOS', 'FDISBULL_QEMU_DOS_BOOT_IMAGE',
                'FDISBULL_QEMU_DOS_MCOPY', 'FDISBULL_QEMU_DOS_FIRMWARE',
                'FDISBULL_QEMU_IMG', 'FDISBULL_FREEDOS_RUNTIME'):
        env[key] = str(Path(env[key]).expanduser().absolute())
    for engine in engines:
        result, receipt = run_owned_cold(
            [sys.executable, '-B', str(script), engine], cwd=tmp_path,
            env=env,
            log_path=tmp_path / (engine + '.log'), receipt_path=tmp_path / (engine + '-owner.json'),
            timeout=150)
        assert result.returncode == 0 and receipt['passed']
        assert receipt['leader_reaped'] and receipt['group_gone'] and not receipt['cleanup_error']
        record_property(engine + '_cold_owner_reaped', True)
    with Project(tmp_path / 'snake.fdb') as project:
        runs = project.debug_runs()['runs']
        assert len(runs) == len({r['id'] for r in runs}) == 4
        assert all(r['ended'] and r['metadata']['source_sha256'] == SNAKE_SHA for r in runs)
        for engine in engines:
            saved = request[engine]
            assert project.debug_state_info(saved['artifact'])['sha256'] == saved['sha256']
            record_property(engine + '_state_sha256', saved['sha256'])
            record_property(engine + '_rendered_rgb_sha256', saved['rendered']['rgb_sha256'])
    assert _tree(root) == request['tree'] and digest(source) == digest(SNAKE) == SNAKE_SHA
    assert _pins(runtime) == request['pins']
    for name, value in request['pins'].items():
        record_property(name + '_sha256', value)
    record_property('source_sha256', SNAKE_SHA)
    record_property('saved_key_events', request['qemu']['keys'])
    for phase in ('before', 'future'):
        row = request['qemu'][phase]
        record_property(phase + '_playfield_sha256', row['game_sha256'])
        for field in ('tick_count', 'score', 'turn_queued', 'direction'):
            record_property(phase + '_' + field, row['state'][field])
    record_property('cold_restore_children', len(engines))
    record_property('foreign_refusals', 2)
    record_property('stale_session_refused', True)
    record_property('guest_exit_code', 0)


if __name__ == '__main__':
    if not __debug__ or sys.argv[1:] not in (['qemu'], ['dosbox']):
        raise SystemExit(2)
    signal.signal(signal.SIGTERM, terminate_as_exception)
    _cold(Path.cwd(), sys.argv[1])
