"""Opt-in local default tests on an authored COM and MZ. No legacy runtime required."""
from hashlib import sha256
import json
import os
from pathlib import Path
import struct
import subprocess
import sys

import pytest

from fdisbull import dos_default, dos_session, qemu_image
from fdisbull.project import Project
from support.qemu_child_python import child_pythonpath


TAIL = '  /X  "CAFÉ  '


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    if os.environ.get('FDISBULL_REQUIRE_QEMU_DEFAULT') != '1':
        pytest.skip('Select the local candidate and the matching reviewed native QEMU producer')
    for name in ('FDISBULL_QEMU_DOS', 'FDISBULL_QEMU_DOS_MCOPY', 'FDISBULL_QEMU_DOS_FIRMWARE',
                 'FDISBULL_FREEDOS_RUNTIME', 'FDISBULL_QEMU_IMG'):
        assert Path(os.environ[name]).is_absolute() and Path(os.environ[name]).exists()
    for key in tuple(os.environ):
        if 'DOSBOX' in key:
            monkeypatch.delenv(key)
    monkeypatch.setenv('FDISBULL_TARGET_STORE', str(tmp_path / 'objects'))
    # A default workspace must never consume this test-only disk selector.
    monkeypatch.setenv('FDISBULL_QEMU_DOS_BOOT_IMAGE', str(tmp_path / 'absent'))
    assert sha256(Path(os.environ['FDISBULL_QEMU_DOS']).read_bytes()).hexdigest() == dos_default._PRODUCERS[sys.platform]
    return dos_default._PRODUCERS[sys.platform]


def program(tmp_path, kind):
    game = tmp_path / 'game'
    game.mkdir()
    body = bytes.fromhex('b8254ccd21')  # mov ax,4c25h; int 21h
    if kind == 'MZ':
        target = game / 'EXIT.EXE'
        body = body.ljust(1024, b'\0')
        size = 32 + len(body)
        raw = struct.pack('<2s13H', b'MZ', size % 512, (size + 511) // 512,
                          0, 2, 0, 0xffff, 0, 0x400, 0, 0, 0, 0x1c, 0).ljust(32, b'\0') + body
    else:
        target = game / 'EXIT.COM'
        raw = body
    target.write_bytes(raw)
    database = tmp_path / 'program.fdb'
    with Project.create(database, target, **({'image': 'com'} if kind == 'COM' else {})) as db:
        assert db.meta['format'] == kind
    return database, target, raw


def identity(metadata, expected):
    assert metadata['backend'] == 'qemu-dos'
    assert metadata['backend_selection'] == dict(mode='local-default', producer_sha256=expected,
                                                  automatic_fallback=False)
    for name in ('qemu', 'qemu_image'):
        assert metadata['runtime_inputs'][name]['sha256'] == expected


def tail_at_entry(debug):
    info = debug.dos_process_info()
    psp = info['psp_segment']
    address = (int(psp, 0) if isinstance(psp, str) else psp) * 16 + 0x80
    raw = TAIL.encode('cp437')
    assert info['command_tail']['hex'] == raw.hex()
    assert bytes.fromhex(debug.memory(address, length=len(raw) + 2, space='physical')['hex']) == (
        bytes([len(raw)]) + raw + b'\r')


def finish(debug):
    response = debug.run(timeout_ms=15000)
    assert response['outcome'] == 'guest_exit'
    assert response['process']['termination']['code'] == 37


@pytest.mark.parametrize('kind', ['COM', 'MZ'])
def test_implicit_program_cold_restore(tmp_path, runtime, kind, record_property):
    database, target, raw = program(tmp_path, kind)
    options = dict(dos_arguments=TAIL, qemu_checkpoint_tool=os.environ['FDISBULL_QEMU_IMG'],
                   boot_timeout_ms=30000)
    if kind == 'MZ':
        options.update(qemu_clock='virtual')
    with Project(database) as project:
        with project.debugger(game_dir=target.parent, **options) as debug:
            first = debug.vm.process
            identity(debug.metadata, runtime)
            assert debug.vm.transport == 'pipe'
            tail_at_entry(debug)
            state = debug.save_state('entry.qcow2')
            finish(debug)
        assert first.poll() == 0
    with Project(database) as reopened:
        with dos_session.open_session(reopened, os.environ['FDISBULL_QEMU_DOS'], target.parent, **options) as debug:
            second = debug.vm.process
            debug.load_state(state['artifact'])
            third = debug.vm.process
            assert third is not second and second.poll() == 0
            assert debug.vm.inputs['qemu_image']['sha256'] == runtime
            assert debug._checkpoint_launch['_default_producer_sha256'] == runtime
            tail_at_entry(debug)
            finish(debug)
        assert third.poll() == 0
        runs = reopened.debug_runs()['runs']
        assert len(runs) == 2
        for run in runs:
            identity(run['metadata'], runtime)
    assert target.read_bytes() == raw and list(target.parent.iterdir()) == [target]
    record_property('qemu_sha256', runtime)
    record_property('owners_reaped', 3)
    record_property('tail_cp437', TAIL.encode('cp437').hex())
    record_property('exit_code', 37)
    record_property('after_restore', 37)


def test_wrong_live_identity_reaps_unpublished_guest(tmp_path, runtime, monkeypatch, record_property):
    database, target, raw = program(tmp_path, 'COM')
    admit = qemu_image.admit
    observed = []

    def changed(machine, deadline):
        proof = admit(machine, deadline)
        observed.append((machine.process, proof.identity['sha256']))
        # Change the reported identity only, after real QMP admission.
        proof.identity = dict(proof.identity, sha256='0' * 64)
        return proof

    monkeypatch.setattr(qemu_image, 'admit', changed)
    with Project(database) as project:
        with pytest.raises(ValueError, match='Live QEMU image differs'):
            project.debugger(game_dir=target.parent, boot_timeout_ms=30000)
        assert project.debug_runs()['runs'] == []
    assert len(observed) == 1 and observed[0][1] == runtime
    assert observed[0][0].poll() is not None
    assert target.read_bytes() == raw
    record_property('live_identity_simulated_mismatch', True)
    record_property('owners_reaped', 1)
    record_property('persisted_runs', 0)


def command(tool):
    env = dict(os.environ)
    if env.get('FDISBULL_REQUIRE_DOS_TOOLS_CLI') == '1':
        env.pop('PYTHONPATH', None)
        return [str(Path(sys.executable).with_name(tool))], env
    env['PYTHONPATH'] = child_pythonpath()
    module = 'fdisbull.dos_tools' if tool == 'fdisbull-dos' else 'fdisbull'
    return [sys.executable, '-B', '-m', module], env


@pytest.mark.parametrize('route,kind', [
    ('debug', 'COM'), ('serve', 'MZ'), ('fdisbull-dos', 'MZ'), ('z-controller', 'COM'),
])
def test_implicit_command_launch_and_close(tmp_path, runtime, route, kind, record_property):
    from fdisbull.output_limits import MAX_INLINE_BYTES

    database, target, raw = program(tmp_path, kind)
    cmd, env = command('fdisbull-dos' if route == 'fdisbull-dos' else 'fdisbull')
    env['FDISBULL_MAX_OUTPUT_BYTES'] = str(MAX_INLINE_BYTES)
    requests = []
    if route == 'serve':
        cmd += ['serve', '--project', str(database)]
        requests.append(dict(id='rpc', method='debug-launch', params=dict(dos_arguments=TAIL)))
    elif route == 'z-controller':
        actions = tmp_path / 'actions.py'
        actions.write_text("ACTIONS = {'info': {'handler': lambda ctx: ctx.d.dos_process_info()}}\n")
        cmd += ['z-controller', str(database), '--game-dir', str(target.parent), '--actions', str(actions),
                '--dos-arguments', TAIL]
        requests.extend(dict(id=n, verb=verb, params={}) for n, verb in enumerate(('info', 'close'), 1))
    else:
        cmd += ['debug', str(database), '--dos-arguments', TAIL]
    run = subprocess.run(cmd, input=''.join(json.dumps(r) + '\n' for r in requests),
                         text=True, capture_output=True, timeout=90, cwd=target.parent, env=env)
    assert run.returncode == 0, (run.stdout[-1024:], run.stderr[-1024:])
    first, *rest = map(json.loads, run.stdout.splitlines())
    if route == 'z-controller':
        assert first['event'] == 'ready' and first['debugger']['backend'] == 'qemu-dos'
        assert first['debugger']['clock'] == 'virtual'
        assert len(rest) == 2 and all(row['ok'] for row in rest)
        info = rest[0]['result']
    else:
        assert first['ok'] and first['id'] == ('rpc' if route == 'serve' else 'launch')
        assert not rest
        identity(first['result']['mapping'], runtime)
        info = first['result']['process']
    assert info['command_tail']['hex'] == TAIL.encode('cp437').hex()
    with Project(database) as db:
        row, = db.debug_runs()['runs']
        assert row['ended'] is not None
        identity(row['metadata'], runtime)
    assert target.read_bytes() == raw and list(target.parent.iterdir()) == [target]
    record_property('qemu_sha256', runtime)
    record_property('route', route)
    record_property('tail_cp437', info['command_tail']['hex'])
    record_property('persisted_ended', True)


@pytest.mark.parametrize('tool', ['fdisbull', 'fdisbull-dos'])
def test_legacy_path_cannot_be_probed_or_retried(tmp_path, runtime, tool, record_property):
    database, target, raw = program(tmp_path, 'COM')
    cmd, env = command(tool)
    legacy = tmp_path / 'qemu-system-x86_64'
    legacy.write_text('#!/bin/sh\ntouch legacy-ran\nexit 1\n')
    legacy.chmod(0o700)
    # A supplied path must be independently verified even when no default is configured.
    del env['FDISBULL_QEMU_DOS']
    env['FDISBULL_DOSBOX'] = str(legacy)
    run = subprocess.run(cmd + ['debug', str(database), '--executable', str(legacy)],
                         input='', text=True, capture_output=True, timeout=20, cwd=target.parent, env=env)
    assert run.returncode == 1
    error = json.loads(run.stdout)
    assert not error['ok'] and '--backend dosbox' in error['error']['message']
    assert 'reviewed direct QEMU' in error['error']['message']
    with Project(database) as db:
        assert db.debug_runs()['runs'] == []
    assert target.read_bytes() == raw and list(target.parent.iterdir()) == [target]
    record_property('persisted_runs', 0)


def test_malformed_freedos_component_returns_one_z_error(tmp_path, runtime, record_property):
    from fdisbull.freedos_runtime import FORMAT, VERSION

    database, target, raw = program(tmp_path, 'MZ')
    cmd, env = command('fdisbull')
    actions = tmp_path / 'actions.py'
    actions.write_text("ACTIONS = {}\n")
    component = tmp_path / 'broken'
    component.mkdir()
    (component / 'manifest.json').write_text(json.dumps(dict(format=FORMAT, version=VERSION, files=None)))
    env['FDISBULL_FREEDOS_RUNTIME'] = str(component)
    run = subprocess.run(cmd + ['z-controller', str(database), '--game-dir', str(target.parent),
                                '--actions', str(actions)], input='', text=True, capture_output=True,
                         env=env, cwd=target.parent, timeout=30)
    assert run.returncode == 1 and 'Traceback' not in run.stderr
    result = json.loads(run.stdout)
    assert result['ok'] is False and 'Invalid FreeDOS runtime manifest' in result['error']
    assert '--backend dosbox' in result['error']
    with Project(database) as db:
        assert db.debug_runs()['runs'] == []
    assert target.read_bytes() == raw
    record_property('persisted_runs', 0)
