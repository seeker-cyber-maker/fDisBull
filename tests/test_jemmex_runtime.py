"""Read-only FreeDOS/JemmEx admission on an authored floppy, without running a guest."""
from copy import deepcopy
from hashlib import sha256
import struct

import pytest

from fdisbull import jemmex_runtime as runtime
from fdisbull.dosbox_rpc import DebuggerError
from fdisbull.qemu_dos import QemuDOSSession
from fdisbull.qemu_dos_v86 import exec_context, selected_context
from test_dos_process_image import authored_fat
from test_qemu_dos_v86 import boundary


def _image(*, config=runtime.CONFIG, driver=b'authored manager', startup=b'@ECHO OFF\r\n'):
    # Only directory entries point into subdirectories. Allocate the child
    # entries in ordinary FAT12 clusters and move them under their parents.
    raw = bytearray(authored_fat({
        'FDCONFIG.SYS': config, 'FDAUTO.BAT': startup, 'JEMMEX.EXE': driver,
        'KERNEL.SYS': b'authored kernel', 'FREEDOS': bytes(512),
        'BIN': bytes(512), 'COMMAND.COM': b'authored shell',
    }))
    root = 19 * 512
    for index in (5, 4):
        offset = root + index * 32
        cluster = struct.unpack_from('<H', raw, offset + 26)[0]
        data = (33 + cluster - 2) * 512
        raw[offset + 11] = 0x10
        raw[offset + 28:offset + 32] = bytes(4)
        raw[data:data + 32] = raw[offset + 32:offset + 64]
        raw[offset + 32:offset + 64] = bytes(32)
    return bytes(raw)


@pytest.fixture
def floppy(tmp_path, monkeypatch):
    contents = {'JEMMEX.EXE': b'authored manager', 'KERNEL.SYS': b'authored kernel',
                r'FREEDOS\BIN\COMMAND.COM': b'authored shell'}
    assert contents.keys() == runtime._COMPONENTS.keys()
    monkeypatch.setattr(runtime, '_COMPONENTS', {k: sha256(v).hexdigest() for k, v in contents.items()})
    image = tmp_path / 'input.img'
    image.write_bytes(_image())
    return image


def test_named_profile_pins_members_but_never_infers_an_active_manager(floppy, tmp_path):
    admit = QemuDOSSession._admit_guest_profile
    original = floppy.read_bytes()
    profile = runtime.prepare_jemmex_profile(floppy)
    assert profile == admit('jemmex-freedos', floppy) == admit(runtime.PROFILE, floppy)
    assert profile['members'].keys() == {*runtime._COMPONENTS, 'FDCONFIG.SYS', 'FDAUTO.BAT'}
    assert profile['boot_image']['sha256'] == sha256(original).hexdigest()
    assert profile['memory_manager'] == dict(configured='jemmex', observed='unknown', options=['NORAM'])
    assert profile['guest_os']['observed'] == 'unknown' and profile['runtime_validation'] == 'not_run'
    forged = deepcopy(profile)
    forged['memory_manager']['observed'] = 'active'
    forged['guest_os']['observed'] = 'verified'
    assert admit(forged, floppy) == profile
    assert admit('dos', floppy)['memory_manager']['configured'] == 'unknown'
    assert admit('dos', floppy)['profile_sha256'] != profile['profile_sha256']
    other = tmp_path / 'copy.img'
    other.write_bytes(original)
    assert admit(profile, other)['boot_image']['path'] == str(other.resolve())
    assert floppy.read_bytes() == original
    other.write_bytes(_image(startup=b'REM another startup\r\n'))
    with pytest.raises(ValueError, match='boot image changed'):
        admit(profile, other)


@pytest.mark.parametrize('mutation', [
    dict(driver=b'other version'), dict(config=runtime.CONFIG.replace(b' NORAM', b'')),
    dict(config=runtime.CONFIG + b'DEVICE=\\OTHER.SYS\r\n'), dict(config=b'[menu]\r\n' + runtime.CONFIG),
    dict(config=runtime.CONFIG.replace(b'FDAUTO', b'AUTOEXEC')),
])
def test_unselected_manager_or_configuration_rejected(floppy, mutation):
    floppy.write_bytes(_image(**mutation))
    with pytest.raises(ValueError, match='JemmEx'):
        runtime.prepare_jemmex_profile(floppy)


def test_unidentified_driver_is_not_accepted_by_filename(tmp_path):
    disk = tmp_path / 'input.img'
    disk.write_bytes(_image())
    with pytest.raises(ValueError, match='JEMMEX.EXE'):
        runtime.prepare_jemmex_profile(disk)


@pytest.mark.parametrize(('field', 'bad'), [
    ('schema', True), ('profile', 'dos-pc-v1'), ('profile_sha256', '0' * 64),
    ('boot_image', None), ('members', {}), ('machine', {'cpu': '486'}),
])
def test_supplied_profile_must_reproduce_from_the_original_disk(floppy, field, bad):
    selected = runtime.prepare_jemmex_profile(floppy)
    selected[field] = bad
    with pytest.raises(ValueError):
        runtime.admit_jemmex_profile(selected, floppy)


def test_explicit_v86_context_does_not_carry_across_managers_or_modes(floppy, boundary):
    from types import SimpleNamespace

    qemm, native = boundary
    profile = runtime.prepare_jemmex_profile(floppy)
    context = exec_context(profile, native, 0x2000, 0x100)
    assert context['profile_sha256'] == profile['profile_sha256']
    assert context['cpu_mode'] == 'v86'
    owner = SimpleNamespace(guest_profile=profile, _process=dict(v86_context=context))
    assert selected_context(owner, native) == context
    with pytest.raises(DebuggerError, match='requires a V86'):
        exec_context(profile, dict(native, cpu_mode='real'), 0x2000, 0x100)
    for wrong in (dict(profile, memory_manager=qemm['memory_manager']),
                  dict(qemm, memory_manager=profile['memory_manager'])):
        with pytest.raises(DebuggerError, match='selected paged'):
            exec_context(wrong, native, 0x2000, 0x100)
    owner.guest_profile = qemm
    with pytest.raises(DebuggerError, match='address context changed'):
        selected_context(owner, native)


def test_private_builder_uses_a_new_destination_and_validates_the_copy(floppy, tmp_path, monkeypatch):
    from pathlib import Path
    import sys

    from fdisbull.freedos_runtime import LOCK

    original = floppy.read_bytes()
    driver = tmp_path / 'JEMMEX.EXE'
    driver.write_bytes(b'authored manager')
    destination = tmp_path / 'private'
    tool = tmp_path / 'mcopy'
    tool.symlink_to(sys.executable)
    calls = []
    fail = False

    def copy(argv, **kwargs):
        assert argv[0] == str(tool) and argv[1] == '-i' and argv[3] == '-o'
        image, source = Path(argv[2]), Path(argv[4])
        assert source.parent == image.parent and image.parent.parent == destination
        assert argv[5] == '::' + source.name
        assert kwargs == dict(check=True, timeout=15, capture_output=True)
        calls.append((source.name, source.read_bytes()))
        if source.name == 'JEMMEX.EXE':
            image.write_bytes(_image(startup=b'REM not the requested startup\r\n' if fail else calls[1][1]))

    monkeypatch.setattr(runtime.subprocess, 'run', copy)
    with pytest.raises(ValueError, match='locked release'):
        runtime.build_jemmex_image(floppy, driver, destination, mcopy=tool)
    assert not destination.exists() and not calls
    monkeypatch.setitem(LOCK, 'boot', sha256(original).hexdigest())
    profile = runtime.build_jemmex_image(floppy, driver, destination, mcopy=tool)
    assert calls[0] == ('FDCONFIG.SYS', runtime.CONFIG)
    assert calls[1][0] == 'FDAUTO.BAT' and calls[2] == ('JEMMEX.EXE', driver.read_bytes())
    assert list(destination.iterdir()) == [destination / 'system.img']
    assert runtime.prepare_jemmex_profile(destination / 'system.img') == profile
    with pytest.raises(FileExistsError):
        runtime.build_jemmex_image(floppy, driver, destination, mcopy=tool)
    assert len(calls) == 3
    calls.clear()
    destination = tmp_path / 'inconsistent'
    fail = True
    with pytest.raises(ValueError, match='startup differs'):
        runtime.build_jemmex_image(floppy, driver, destination, mcopy=tool)
    assert not (destination / 'system.img').exists()
    assert floppy.read_bytes() == original and driver.read_bytes() == b'authored manager'


def test_jemmex_profile_is_explicit_in_debug_cli():
    from fdisbull.cli import parser

    commands = parser()
    argv = ['debug', 'selected.fdb', '--executable', 'qemu-system-x86_64', '--backend', 'qemu-dos']
    assert commands.parse_args(argv).guest_profile is None
    for name in ('jemmex-freedos', runtime.PROFILE):
        assert commands.parse_args([*argv, '--guest-profile', name]).guest_profile == name
