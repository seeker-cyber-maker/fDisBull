"""Host-only admission, command and restore checks. No emulator or disk tools."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from fdisbull import cli, qemu_dos_checkpoint as checkpoint, qemu_dos_process as dos, qemu_machine as machine
from fdisbull.debugger import DebugWorkspace
from fdisbull.qemu_clock import machine_clock_configuration
from test_qemu_dos_checkpoint_payload import Session, _capture_mocks, project
from test_qemu_dos_process import com_project


OPTIONS = dict(qemu_clock='virtual', qemu_checkpoint_tool='img', qemu_firmware='rom',
               qemu_disk_read_profile='sync-pio')


def test_cli_json_and_python_disk_profile(com_project, tmp_path, monkeypatch):
    captured = []
    def create(project, executable, game_dir, **kwargs):
        captured.append(kwargs)
        return SimpleNamespace(project=project, run_id='test', status=lambda: {'run': 'test'})

    monkeypatch.setattr(dos, 'QemuDOSProcessSession', create)
    com_project.debugger('qemu', tmp_path, backend='qemu-dos')
    assert 'disk_read_profile' not in captured.pop()
    com_project.debugger('qemu', tmp_path, backend='qemu-dos', **OPTIONS)
    assert captured.pop()['disk_read_profile'] == 'sync-pio'
    launches = []
    monkeypatch.setattr(cli, 'serve', lambda path, options: launches.append(dict(project=path, **options)) or 0)
    args = ['debug', str(com_project.path), '--executable', 'qemu', '--backend', 'qemu-dos']
    assert cli.main(args) == 0
    assert 'qemu_disk_read_profile' not in launches.pop()
    assert cli.main(args + ['--qemu-clock', 'virtual', '--qemu-checkpoint-tool', 'img',
                            '--qemu-firmware', 'rom', '--qemu-disk-read-profile', 'sync-pio']) == 0
    workspace = DebugWorkspace()
    try:
        reply = cli.respond(dict(id=1, method='debug-launch', params=launches.pop()), debugger=workspace)
        assert reply['ok'], reply
        assert captured.pop()['disk_read_profile'] == 'sync-pio'
    finally:
        for session in workspace.sessions.values():
            session.project.__exit__()


@pytest.mark.parametrize('change', [
    dict(backend='dosbox'), dict(backend='qemu-machine'), dict(qemu_clock=None),
    dict(qemu_clock='standard'), dict(qemu_clock='instruction'), dict(qemu_checkpoint_tool=None),
    dict(qemu_firmware=None), dict(qemu_disk_read_profile=True), dict(qemu_disk_read_profile='auto'),
])
def test_factory_refuses_before_staging(com_project, tmp_path, monkeypatch, change):
    monkeypatch.setattr(dos, 'QemuDOSProcessSession', lambda *a, **k: pytest.fail('staged'))
    with pytest.raises(ValueError, match='sync-pio|qemu_disk_read_profile'):
        com_project.debugger('absent', tmp_path, **(dict(OPTIONS, backend='qemu-dos') | change))


def test_process_binds_relaunch_and_refuses_floppy(com_project, tmp_path, monkeypatch):
    disk = tmp_path / 'authored.img'
    disk.write_bytes(bytes(510) + b'\x55\xaa')
    owner = dos.QemuDOSProcessSession.__new__(dos.QemuDOSProcessSession)
    options = dict(boot_image=disk, clock_profile='virtual', firmware='rom', checkpoint_tool='img',
                   disk_read_profile='sync-pio', mcopy='mcopy')
    with pytest.raises(ValueError, match='virtual clock'):
        owner.__init__(com_project, 'qemu', tmp_path, **dict(options, clock_profile='standard'))
    monkeypatch.setattr('fdisbull.dos_process_image.prepare_process_disk', lambda *a, **k: dict(
        original_boot_image=owner.guest_profile['boot_image'], prepared_boot_image=owner.guest_profile['boot_image']))
    def intercept(**kwargs):
        assert kwargs['disk_read_profile'] == 'sync-pio'
        raise RuntimeError('before launch')
    monkeypatch.setattr(dos, 'QemuMachine', intercept)
    with pytest.raises(RuntimeError, match='before launch'):
        owner.__init__(com_project, 'qemu', tmp_path, **options)
    assert owner._checkpoint_launch['disk_read_profile'] == 'sync-pio'
    disk.write_bytes(disk.read_bytes() + bytes(160 * 1024 - 512))
    with pytest.raises(ValueError, match='IDE checkpoint disk'):
        owner.__init__(com_project, 'qemu', tmp_path, **options)


@pytest.mark.parametrize('change', [
    dict(boot_device='floppy'), dict(checkpoint_tool=None), dict(clock_profile='standard'),
    dict(clock_profile='instruction'), dict(firmware=None), dict(disk_read_profile='other'),
])
def test_machine_refuses_before_executable_access(change):
    options = dict(boot_image='disk', paused=True, cpus=1, firmware='rom', clock_profile='virtual',
                   checkpoint_tool='img', disk_read_profile='sync-pio')
    with pytest.raises(ValueError, match='sync-pio'):
        machine.QemuMachine('absent', **dict(options, **change))


@pytest.mark.parametrize('profile', [None, 'sync-pio'])
def test_exact_device_and_identity_on_launch_and_replacement(tmp_path, monkeypatch, profile):
    tool = tmp_path / 'tool'
    tool.write_bytes(b'host fixture')
    tool.chmod(0o700)
    disk = tmp_path / 'disk'
    disk.write_bytes(bytes(512))
    monkeypatch.setattr('fdisbull.qemu_image.require_platform', lambda: None)
    monkeypatch.setattr('fdisbull.qemu_image.launcher_hash', lambda *a: '0' * 64)
    monkeypatch.setattr(machine, 'firmware_identity', lambda *a: {'path': 'rom'})
    monkeypatch.setattr('fdisbull.qemu_checkpoint.validate_qcow_header', lambda *a: None)
    attempts = []
    def refuse(argv, **kwargs):
        attempts.append(argv)
        raise OSError('unsupported device property')
    def output(argv, **kwargs):
        return 'QEMU emulator version 10.0' if '--version' in argv else '{"format":"qcow2"}'
    monkeypatch.setattr(machine, 'subprocess', SimpleNamespace(
        Popen=refuse, check_output=output, run=lambda argv, **k: Path(argv[-1]).write_bytes(b'qcow'),
        PIPE=-1, STDOUT=-2, DEVNULL=-3))
    for restore in (None, disk):
        vm = machine.QemuMachine.__new__(machine.QemuMachine)
        with pytest.raises(ValueError, match='unsupported device property'):
            vm.__init__(tool, boot_image=disk, paused=True, cpus=1, firmware='rom', checkpoint_tool=tool,
                        clock_profile='virtual', disk_read_profile=profile, _checkpoint_image=restore)
        assert len(attempts) == 1
        argv = attempts.pop()
        device = 'ide-hd,drive=disk0' + (',x-fdisbull-sync-pio-read=on' if profile else '')
        assert argv[argv.index('-device') + 1] == device
        assert sum('sync-pio' in arg for arg in argv) == int(profile is not None)
        assert ('disk_read_profile' in vm.machine_configuration) == (profile is not None)
        assert vm.machine_configuration.get('disk_read_profile') == profile


@pytest.mark.parametrize('saved,active', [(False, True), (True, False), (True, True), (False, False)])
def test_archive_identity_checked_before_replacement(project, tmp_path, monkeypatch, saved, active):
    session = Session(*project, tmp_path)
    compatibility = checkpoint._compatibility
    _capture_mocks(monkeypatch, session)
    monkeypatch.setattr(checkpoint, '_compatibility', compatibility)
    session.vm.inputs = dict(qemu_image=dict(sha256='a' * 64, version='host fixture'))
    session.guest_profile = dict(profile='dos', schema=1, machine={'boot_device': 'ide'},
        profile_sha256='a' * 64, boot_image=dict(size=512, sha256='b' * 64))
    def select(enabled):
        session.vm.machine_configuration = dict(clock_profile=machine_clock_configuration('virtual', 1), cpus=1,
            boot_device='ide', disk='private-standalone-qcow2', firmware='explicit-directory')
        if enabled:
            session.vm.machine_configuration['disk_read_profile'] = 'sync-pio'
    select(saved)
    artifact = checkpoint.save_process_state(session, 'host.qcow2', 1024 * 1024)['artifact']
    listing = session.project.debug_artifacts()['artifacts'][0]['metadata']
    assert ('disk_read_profile' in listing) == saved
    assert ('disk_read_profile' in session.project.debug_state_info(artifact)) == saved
    # Older sync-pio archives have only the hashed sidecar field. Inspection
    # must derive the mode without changing the registered listing.
    listing.pop('disk_read_profile', None)
    def publish(metadata):
        with session.project.transaction(True):
            session.project.db.execute('UPDATE debug_artifacts SET metadata=? WHERE id=?',
                                       (json.dumps(metadata), artifact))
    publish(listing)
    report = session.project.debug_state_info(artifact)
    assert ('disk_read_profile' in report) == saved
    assert session.project.debug_artifacts()['artifacts'][0]['metadata'] == listing
    select(active)
    monkeypatch.setattr(checkpoint, '_source', lambda s: None)
    monkeypatch.setattr(checkpoint, '_decode_origin', lambda *a: {})
    monkeypatch.setattr('fdisbull.qemu_instrumented_checkpoint.validate', lambda *a: None)
    if active:
        session._checkpoint_launch['disk_read_profile'] = 'sync-pio'
    def replacement(**kwargs):
        assert saved == active
        assert ('disk_read_profile' in kwargs) == saved
        assert kwargs.get('disk_read_profile') == ('sync-pio' if saved else None)
        assert kwargs['_checkpoint_image'].read_bytes() == b'authored qcow bytes'
        raise RuntimeError('reached matching replacement')
    monkeypatch.setattr(machine, 'QemuMachine', replacement)
    if saved == active:
        for bad in (True, None, ['sync-pio'], 'async', {} if saved else 'sync-pio'):
            publish(dict(listing, disk_read_profile=bad))
            with pytest.raises(ValueError, match='disk read profile'):
                session.project.debug_state_info(artifact)
            with pytest.raises(ValueError, match='disk read profile'):
                checkpoint.load_process_state(session, artifact, 5000)
            assert not session.closed
        publish(listing)
        with pytest.raises(RuntimeError, match='reached matching replacement'):
            checkpoint.load_process_state(session, artifact, 5000)
    else:
        with pytest.raises(ValueError, match='runtime identity differs'):
            checkpoint.load_process_state(session, artifact, 5000)
        assert not session.closed


@pytest.mark.parametrize('change', [
    dict(cpus=True), dict(cpus=2), dict(boot_device='floppy'), dict(disk='raw'),
    dict(firmware=None), dict(clock_profile=[]), dict(clock_profile={'profile': 'instruction'}),
    dict(clock_profile=dict(machine_clock_configuration('virtual', 1), shift=7.0)),
    dict(disk_read_profile=False), dict(disk_read_profile=None), dict(disk_read_profile=['sync-pio']),
])
def test_read_profile_requires_coherent_machine(change):
    config = dict(disk_read_profile='sync-pio', cpus=1, boot_device='ide',
                  clock_profile=machine_clock_configuration('virtual', 1), disk='private-standalone-qcow2',
                  firmware='explicit-directory')
    with pytest.raises(ValueError, match='disk read profile'):
        checkpoint.disk_read_hint(dict(config, **change))
