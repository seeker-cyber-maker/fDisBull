"""Local COM/MZ default selection, without a running emulator."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from fdisbull import cli, debugger, dos_default, dos_session, dos_tools, freedos_runtime
# The workspace binds resolve_runtime on import. Load it before any test
# substitutes a resolver, so other tests cannot inherit the synthetic one.
from fdisbull import dos_process_image, dos_workspace_launch, qemu_dos_process, qemu_machine
from fdisbull.project import Project

QEMU = 'FDISBULL_QEMU_DOS'
MCOPY = QEMU + '_MCOPY'
FIRMWARE = QEMU + '_FIRMWARE'
RUNTIME = 'FDISBULL_FREEDOS_RUNTIME'


def test_implicit_producers_match_reviewed_inputs():
    ledger = json.loads((Path(dos_default.__file__).parent / 'data/dos-migration.json').read_bytes())
    pins = ledger['surface_reviews']['core-control']['inputs']
    assert dos_default._PRODUCERS == {'darwin': pins['qemu'], 'linux': pins['linux_qemu']}


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    """Use a synthetic producer pin only in tests which cannot start a process."""
    for var in (QEMU, MCOPY, FIRMWARE, RUNTIME, 'FDISBULL_DOSBOX'):
        monkeypatch.delenv(var, raising=False)
    for name in ('qemu', 'mtools', 'dosbox'):
        tool = tmp_path / name
        tool.write_bytes(name.encode())
        tool.chmod(0o700)
    (tmp_path / 'mcopy').symlink_to('mtools')
    firmware = tmp_path / 'roms'
    firmware.mkdir()
    (firmware / 'bios-256k.bin').write_bytes(b'rom')
    (firmware / 'vgabios-stdvga.bin').write_bytes(b'vga')
    (tmp_path / 'component').mkdir()
    paths = {QEMU: tmp_path / 'qemu', MCOPY: tmp_path / 'mcopy', FIRMWARE: firmware,
             RUNTIME: tmp_path / 'component'}
    for var, path in paths.items():
        monkeypatch.setenv(var, str(path))
    monkeypatch.setenv('FDISBULL_DOSBOX', str(tmp_path / 'dosbox'))
    monkeypatch.setenv('FDISBULL_TARGET_STORE', str(tmp_path / 'objects'))
    monkeypatch.setitem(dos_default._PRODUCERS, sys.platform, sha256(b'qemu').hexdigest())
    runtime = Mock(return_value={'root': str(paths[RUNTIME])})
    monkeypatch.setattr(freedos_runtime, 'resolve_runtime', runtime)
    spawn = Mock(side_effect=AssertionError('unexpected process'))
    legacy = Mock(side_effect=AssertionError('unexpected DOSBox fallback'))
    native = Mock()
    monkeypatch.setattr(subprocess, 'Popen', spawn)
    monkeypatch.setattr(debugger, 'DebugSession', legacy)
    monkeypatch.setattr(qemu_dos_process, 'QemuDOSProcessSession', native)
    yield SimpleNamespace(paths=paths, runtime=runtime, native=native, legacy=legacy, spawn=spawn)
    spawn.assert_not_called()
    legacy.assert_not_called()


@pytest.mark.parametrize('fmt', ['COM', 'MZ'])
@pytest.mark.parametrize('style', ['env', 'positional', 'helper', 'disk', 'explicit-inputs'])
def test_default_resolves_before_argument_and_workspace_checks(tmp_path, prepared, fmt, style, monkeypatch):
    db = SimpleNamespace(meta={'format': fmt, 'filename': 'fixture.' + fmt.lower()})
    db.debugger = lambda *a, **kw: Project.debugger(db, *a, **kw)
    tail = '  "unclosed  CAFÉ '
    paths = prepared.paths
    args = {'dos_arguments': tail}
    if style in ('positional', 'explicit-inputs'):
        args.update(executable=paths[QEMU])
    if style == 'explicit-inputs':
        for var in paths:
            monkeypatch.delenv(var)
        args.update(dos_mcopy=paths[MCOPY], qemu_firmware=paths[FIRMWARE],
                    freedos_runtime=paths[RUNTIME], qemu_transport='unix')
    if style == 'disk':
        disk = tmp_path / 'disk.img'
        disk.write_bytes(b'private')
        args.update(dos_boot_image=disk)
    monkeypatch.setenv('FDISBULL_QEMU_DOS_BOOT_IMAGE', str(tmp_path / 'irrelevant'))
    monkeypatch.chdir(tmp_path)
    if style == 'helper':
        session = dos_session.open_session(db, **args)
    else:
        session = db.debugger(**args)
    assert session is prepared.native.return_value and prepared.native.call_count == 1
    call = prepared.native.call_args
    assert call.args == (db, str(paths[QEMU]), str(tmp_path.resolve()))
    assert call.kwargs['arguments'] == tail
    assert call.kwargs['transport'] == ('unix' if style == 'explicit-inputs' else 'pipe')
    assert call.kwargs['firmware'] == str(paths[FIRMWARE])
    assert call.kwargs['mcopy'] == str(paths[MCOPY])
    assert call.kwargs['_default_producer_sha256'] == sha256(b'qemu').hexdigest()
    assert call.kwargs.get('checkpoint_tool') is None
    if style == 'disk':
        assert call.kwargs['boot_image'] == disk and call.kwargs['freedos_runtime'] is None
        prepared.runtime.assert_not_called()
    else:
        assert call.kwargs['boot_image'] is None and call.kwargs['freedos_runtime'] == str(paths[RUNTIME])
        prepared.runtime.assert_called_once_with(paths[RUNTIME])


@pytest.mark.parametrize('variable', [QEMU, MCOPY, FIRMWARE, RUNTIME])
@pytest.mark.parametrize('value', [None, '', 'relative'])
def test_missing_inputs_hold_before_staging(variable, value, monkeypatch, prepared):
    if value is None:
        monkeypatch.delenv(variable)
    else:
        monkeypatch.setenv(variable, value)
    db = SimpleNamespace(meta={'format': 'COM', 'filename': 'demo.com'})
    with pytest.raises(ValueError, match=variable + ".*--backend dosbox"):
        Project.debugger(db)
    prepared.native.assert_not_called()


@pytest.mark.parametrize('defect', ['legacy', 'renamed', 'different', 'not-executable', 'damaged-component',
                                     'firmware', 'shadowed-runtime', 'missing-disk'])
def test_invalid_inputs_leave_no_run(tmp_path, prepared, monkeypatch, defect):
    args = {}
    qemu = prepared.paths[QEMU]
    if defect == 'legacy':
        args['executable'] = tmp_path / 'dosbox'
    elif defect == 'renamed':
        qemu.write_bytes(b'dosbox')
    elif defect == 'different':
        alias = tmp_path / 'other'
        alias.write_bytes(qemu.read_bytes())
        alias.chmod(0o700)
        args['executable'] = alias
    elif defect == 'not-executable':
        qemu.chmod(0o600)
    elif defect == 'damaged-component':
        prepared.runtime.side_effect = ValueError('FreeDOS runtime file identity differs')
    elif defect == 'firmware':
        monkeypatch.setenv(FIRMWARE, str(qemu))
    elif defect == 'shadowed-runtime':
        args.update(dos_boot_image=qemu, freedos_runtime=prepared.paths[RUNTIME])
    elif defect == 'missing-disk':
        args['dos_boot_image'] = tmp_path / 'absent'
    source = tmp_path / 'EXIT.COM'
    source.write_bytes(bytes.fromhex('b8254ccd21'))
    with Project.create(tmp_path / 'case.fdb', source, image='com') as db:
        with pytest.raises(ValueError, match="qemu-dos default unavailable.*--backend dosbox"):
            db.debugger(game_dir=tmp_path, **args)
        assert db.debug_runs()['runs'] == []
    prepared.native.assert_not_called()


def test_changed_launcher_cannot_reach_version_probe(tmp_path, prepared):
    path = prepared.paths[QEMU]
    path.write_bytes(b'dosbox')
    with pytest.raises(ValueError, match='launcher changed before startup'):
        qemu_machine.QemuMachine(path, boot_image=path, paused=True,
                                 _default_producer_sha256=sha256(b'qemu').hexdigest())


def test_no_retry_after_native_error(prepared, tmp_path):
    prepared.native.side_effect = ValueError('native launch failed')
    db = SimpleNamespace(meta={'format': 'MZ', 'filename': 'exit.exe'})
    with pytest.raises(ValueError, match='native launch failed'):
        Project.debugger(db, game_dir=tmp_path)
    assert prepared.native.call_count == 1


def test_workspace_uses_original_directory_and_preserves_request(tmp_path, prepared, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ws = debugger.DebugWorkspace()
    binary = tmp_path / 'EXIT.COM'
    binary.write_bytes(bytes.fromhex('b8254ccd21'))
    db = tmp_path / 'case.fdb'
    with Project.create(db, binary, image='com'):
        pass
    monkeypatch.chdir(tmp_path / 'component')
    prepared.native.side_effect = ValueError('intercept')
    options = {'dos_arguments': ' /v '}
    with pytest.raises(ValueError, match='intercept'):
        ws.invoke('debug-launch', db, options)
    assert prepared.native.call_args.args[-1] == str(tmp_path.resolve())
    assert options == {'dos_arguments': ' /v '} and ws.sessions == {}
    ws.close()


@pytest.mark.parametrize('backend', ['qemu-dos', 'dosbox', 'dosbox-qemu', 'rust-dos'])
def test_explicit_launch_still_requires_an_executable(backend, prepared):
    db = SimpleNamespace(meta={'format': 'COM', 'filename': 'exit.com'})
    with pytest.raises(ValueError, match='explicit executable'):
        Project.debugger(db, backend=backend)
    prepared.native.assert_not_called()


@pytest.mark.parametrize('command', [cli.main, dos_tools.main])
def test_omitted_selector_stays_omitted_until_project_dispatch(monkeypatch, command):
    server = Mock(return_value=0)
    monkeypatch.setattr(cli, 'serve', server)
    assert command(['debug', 'db.fdb', '--dos-arguments', ' A  B ']) == 0
    args, kwargs = server.call_args
    launch = args[1] if len(args) == 2 else kwargs['debug_launch']
    assert args[0] == 'db.fdb' and launch['dos_arguments'] == ' A  B '
    assert not {'executable', 'backend', 'game_dir'} & launch.keys()


@pytest.mark.parametrize('kind', ['missing', 'permission', 'clock'])
def test_invalid_checkpoint_precedes_workspace_and_machine(tmp_path, monkeypatch, prepared, kind):
    unreachable = Mock(side_effect=AssertionError('reached disk staging or machine startup'))
    monkeypatch.setattr(dos_workspace_launch, 'prepare_workspace', unreachable)
    monkeypatch.setattr(dos_process_image, 'prepare_process_disk', unreachable)
    monkeypatch.setattr(qemu_dos_process, 'QemuMachine', unreachable)
    tool = tmp_path / 'qemu-img'
    if kind != 'missing':
        tool.write_bytes(b'checkpoint')
        tool.chmod(0o700 if kind == 'clock' else 0o600)
    db = SimpleNamespace(meta={'format': 'MZ', 'filename': 'exit.exe'})
    reason = 'standard or virtual' if kind == 'clock' else 'qemu_checkpoint_tool'
    with pytest.raises(ValueError, match=reason):
        Project.debugger(db, qemu_checkpoint_tool=tool,
                         qemu_clock='instruction' if kind == 'clock' else 'standard')
    unreachable.assert_not_called()
    prepared.native.assert_not_called()


@pytest.mark.parametrize('timeout', [True, 0, 600001, '100'])
def test_invalid_timeout_precedes_input_inventory(prepared, timeout):
    db = SimpleNamespace(meta={'format': 'COM', 'filename': 'exit.com'})
    with pytest.raises(ValueError, match='startup timeout'):
        Project.debugger(db, boot_timeout_ms=timeout)
    prepared.runtime.assert_not_called()
    prepared.native.assert_not_called()


@pytest.mark.parametrize('elapsed', [0.25, 1.0])
def test_default_input_checks_share_the_startup_budget(monkeypatch, prepared, elapsed):
    from fdisbull import qemu_image

    ticks = iter([50, 50.125, 50 + elapsed])
    monkeypatch.setattr(dos_default, 'time', SimpleNamespace(monotonic=lambda: next(ticks)))
    pin = Mock(return_value=sha256(b'qemu').hexdigest())
    monkeypatch.setattr(qemu_image, 'launcher_hash', pin)
    db = SimpleNamespace(meta={'format': 'COM', 'filename': 'exit.com'})
    if elapsed == 1.0:
        with pytest.raises(TimeoutError, match='budget'):
            Project.debugger(db, boot_timeout_ms=1000)
        prepared.native.assert_not_called()
    else:
        Project.debugger(db, boot_timeout_ms=1000)
        assert prepared.native.call_args.kwargs['boot_timeout_ms'] == 750
    pin.assert_called_once_with(prepared.paths[QEMU], 51)
