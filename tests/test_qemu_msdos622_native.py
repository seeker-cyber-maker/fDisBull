"""Opt-in Microsoft DOS 6.22 HIMEM and EMM386 checks on original floppy media.

These are two different boot configurations. Only the HIMEM-only COM process
uses DOS EXEC source authority. The EMS observation uses a raw machine.
"""
from hashlib import sha256
import os
from pathlib import Path
import struct

import pytest

from fdisbull.project import Project
from fdisbull.qemm_runtime import _FATVolume
from fdisbull.qemu_dos import prepare_dos_profile
from support.dos_memory_services import ems_client, xms_client
from support.dos_process_fixture import digest, write_image_files
from support.ems_window import STOPS, verify_continuation
from test_qemu_dos_memory_services_native import stop
from test_qemu_dos_process_native import (
    assert_completion, create_project, launch_options, process_record, read_bytes,
)


_FILES = {
    'disk': ('FDISBULL_MSDOS622_BOOT_IMAGE', 'b88030401122d234ea6aafba3cfed7de2b7b1782700a67be5498edca6f9fec5d'),
    'himem': ('FDISBULL_MSDOS622_HIMEM_SYS', '615b656d0d094a31cb10ab56ab31273062c535d819e8208d412ad5d022847c93'),
    'emm386': ('FDISBULL_MSDOS622_EMM386_EXE', 'd4a011769db9415402d7be129fffb762fa7d174096bcc921aa5ce85734072635'),
}
_SYSTEM = {
    'IO.SYS': 'e443d6fb7303cd341d59a260262ae2aa20029a54d8e8daac83c1d4efa9042d75',
    'MSDOS.SYS': '6db133420bf04ddbafe310a720fab934db3e7dc9f5a53fc6692d5a01cbbc0d4e',
    'COMMAND.COM': '65fa71b0a34e91feffc31297fb5e24d40767c72fb513e46aaac721bda7836110',
}
_TOOLS = {'executable': 'FDISBULL_QEMU_DOS', 'firmware': 'FDISBULL_QEMU_DOS_FIRMWARE',
          'mcopy': 'FDISBULL_QEMU_DOS_MCOPY', 'nasm': 'NASM', 'checkpoint': 'FDISBULL_QEMU_IMG'}


def _image_members(paths, client):
    config = b'SWITCHES=/F\r\nDOS=LOW\r\nDEVICE=A:\\HIMEM.SYS /TESTMEM:OFF\r\n'
    batch = b'@ECHO OFF\r\nSET FDBSLICE=kept-before-loader\r\n'
    members = {'HIMEM.SYS': paths['himem'].read_bytes()}
    if client is not None:
        config += b'DEVICE=A:\\EMM386.EXE RAM\r\n'
        members.update({'EMM386.EXE': paths['emm386'].read_bytes(), 'EMS.COM': client})
        batch += b'A:\\EMS.COM\r\n'
    config += b'FILES=40\r\nBUFFERS=20\r\nLASTDRIVE=Z\r\n'
    return {**members, 'CONFIG.SYS': config, 'AUTOEXEC.BAT': batch}


def _private_disk(directory, runtime, record, client=None):
    image = directory / 'system.img'
    src = runtime['disk'].read_bytes()
    assert sha256(src).hexdigest() == _FILES['disk'][1]
    with image.open('xb') as f:
        f.write(src)
    members = _image_members(runtime, client)
    write_image_files(image, directory / 'members', runtime['mcopy'], members)
    data = image.read_bytes()
    assert data[:512] == src[:512] and len(data) == len(src) == 1_474_560
    files = _FATVolume(data)
    for name, expected in _SYSTEM.items():
        assert sha256(files.read('\\' + name, maximum=65536)).hexdigest() == expected
    for name, value in members.items():
        assert files.read('\\' + name, maximum=len(value)) == value
    for name, key in [('CONFIG.SYS', 'config'), ('AUTOEXEC.BAT', 'batch')]:
        record(key + '_sha256', sha256(members[name]).hexdigest())
    record('prepared_sha256', sha256(data).hexdigest())
    return dict(image=image, prepared_sha256=sha256(data).hexdigest())


@pytest.fixture
def msdos622(record_property):
    names = {**_TOOLS, **{k: n for k, (n, _) in _FILES.items()}}
    missing = [n for n in names.values() if not os.environ.get(n)]
    if missing:
        msg = 'Microsoft DOS memory service inputs missing ' + ', '.join(missing)
        if os.environ.get('FDISBULL_REQUIRE_MSDOS622') == '1':
            pytest.fail(msg)
        pytest.skip(msg)
    runtime = {k: Path(os.environ[n]).expanduser().absolute() for k, n in names.items()}
    assert runtime['firmware'].is_dir()
    for key in ('executable', 'checkpoint', 'mcopy', 'nasm'):
        assert runtime[key].is_file() and os.access(runtime[key], os.X_OK)
    for key, (_, expected) in _FILES.items():
        assert digest(runtime[key]) == expected, key
        record_property(key + '_sha256', expected)
    record_property('qemu_sha256', digest(runtime['executable']))
    record_property('qemu_img_sha256', digest(runtime['checkpoint']))
    try:
        yield runtime
    finally:
        for key, (_, expected) in _FILES.items():
            assert digest(runtime[key]) == expected, key


def test_himem_locked_block_and_dos_exit(tmp_path, msdos622, record_property):
    runtime = msdos622
    code, offsets = xms_client(tmp_path, runtime['nasm'])
    disk = _private_disk(tmp_path, runtime, record_property)
    options = launch_options(runtime, disk, dos_startup_batch='AUTOEXEC.BAT',
                             qemu_checkpoint_tool=str(runtime['checkpoint']))
    binary, project = create_project(tmp_path, code)
    payload = bytes((i * 73 + (i >> 3) + 19) & 255 for i in range(1024))

    def locked(debug):
        regs = debug.registers()
        assert regs['cpu_mode'] == 'real' and int(regs['linear_pc'], 16) == addr['locked']
        state = read_bytes(debug, addr['stage'], 9)
        stage, version, handle, physical = struct.unpack('<BHHI', state)
        assert stage == 1 and version >= 0x0200 and handle and physical >= 0x100000
        assert read_bytes(debug, addr['source'], 1024) == bytes(1024)
        assert read_bytes(debug, addr['destination'], 1024) == b'\xcc' * 1024
        assert read_bytes(debug, physical + 896, 1024) == payload
        return state

    def finish(debug):
        stop(debug, addr['released'])
        assert read_bytes(debug, addr['stage'], 1) == b'\x02'
        assert read_bytes(debug, addr['destination'], 1024) == payload
        assert_completion(debug, debug.run(timeout_ms=15000), exit_code=42)

    with project, project.debugger(runtime['executable'], tmp_path, **options) as debug:
        process = process_record(debug)
        dos = process['dos_version']
        assert (dos['major'], dos['minor']) == (6, 22)
        addr = {k: process['psp_segment'] * 16 + off for k, off in offsets.items()}
        assert read_bytes(debug, addr['source'], 1024) == payload
        stop(debug, addr['locked'])
        state = locked(debug)
        saved = debug.save_machine_state()
        first, run = debug.vm.process, debug.run_id
        finish(debug)
    assert first.poll() is not None
    with Project(tmp_path / 'program.fdb') as project, project.debugger(
            runtime['executable'], tmp_path, **options) as debug:
        fresh = debug.vm.process
        assert debug.run_id != run and read_bytes(debug, addr['stage'], 1) == b'\0'
        loaded = debug.load_machine_state(saved['artifact'], timeout_ms=60000)
        assert loaded['machine_state_restored'] and loaded['sha256'] == saved['sha256']
        assert loaded['origin_run'] == run and loaded['capture_epoch'] != process['capture_epoch']
        assert fresh.poll() is not None and not debug.dos_process_info()['source_mapping']['live']
        receiver = debug.vm.process
        assert receiver is not fresh and receiver.poll() is None and locked(debug) == state
        finish(debug)
    assert receiver.poll() is not None
    assert binary.read_bytes() == code and digest(disk['image']) == disk['prepared_sha256']
    record_property('dos_version', '6.22')
    record_property('client_sha256', sha256(code).hexdigest())
    record_property('xms_version', hex(struct.unpack_from('<H', state, 1)[0]))
    record_property('payload_sha256', sha256(payload).hexdigest())
    record_property('checkpoint_sha256', saved['sha256'])
    record_property('guest_return_codes', '42,42')
    record_property('owners_reaped', 3)


def _window(debug, stage):
    """Read the raw guest's own INT 67h report without claiming EXEC identity."""
    regs = debug.registers()
    assert regs['cpu_mode'] == 'v86' and regs['address_state']['paging'] is True
    assert int(regs['linear_pc'], 16) == STOPS[stage]
    report = bytes.fromhex(debug.memory(0x71200, length=12, space='virtual')['hex'])
    magic, phase, error, psp, handle, segment = struct.unpack('<4sBBHHH', report)
    assert (magic, phase, error) == (b'EMS1', stage, 0)
    frame = segment * 16
    assert 0 < psp < 0x6000 and 0xa0000 <= frame <= 0xf0000 and not frame % 4096
    row = dict(stage=stage, psp=psp, handle=handle, frame=frame, pages=[], layers=[])
    if stage == 4:
        return row
    base = 0x2468 if stage % 2 else 0x1357
    expected = struct.pack('<8192H', *((base + i * 257) & 65535 for i in range(8192)))
    view = bytes.fromhex(debug.memory(frame, length=16384, space='virtual')['hex'])
    assert view == expected
    row['sha256'] = sha256(view).hexdigest()
    for offset in range(0, len(view), 4096):
        translation = debug.memory_translation(frame + offset, length=4096)
        assert translation['status'] == 'mapped' and translation['page_size'] == 4096
        layer = translation['backing_layer']
        assert layer['bytes_verified'] and layer['length'] == 4096 and layer['run'] == debug.run_id
        assert int(layer['linear_page'], 16) == frame + offset and layer['page_offset'] == 0
        address = int(layer['physical_page'], 16)
        assert address == int(translation['physical_address'], 16)
        assert read_bytes(debug, address, 4096) == bytes.fromhex(translation['data_hex']) == expected[offset:offset+4096]
        row['pages'].append(layer['physical_page'])
        row['layers'].append(layer['id'])
    assert len(set(row['pages'])) == len(set(row['layers'])) == 4
    return row


@pytest.mark.parametrize('cut', [1, 2], ids=['page1', 'page0'])
def test_emm386_ram_remap_and_release(tmp_path, msdos622, record_property, cut):
    runtime = msdos622
    client = ems_client(tmp_path, runtime['nasm'])
    disk = _private_disk(tmp_path, runtime, record_property, client=client)
    opts = dict(backend='qemu-dos', qemu_transport='pipe', qemu_firmware=runtime['firmware'],
                guest_profile=prepare_dos_profile(disk['image']), qemu_checkpoint_tool=str(runtime['checkpoint']))
    database = tmp_path / 'ems.fdb'
    with Project.create(database, disk['image'], arch='x86', bits=32, base=0x7c00, entry=0x7c00) as project, \
            project.debugger(runtime['executable'], tmp_path, **opts) as debug:
        original = []
        first, run = debug.vm.process, debug.run_id
        for stage in range(1, 5):
            stop(debug, STOPS[stage])
            original.append(_window(debug, stage))
            if stage == cut:
                saved = debug.save_state()
    assert first.poll() is not None

    with Project(database) as project, project.debugger(runtime['executable'], tmp_path, **opts) as debug:
        fresh = debug.vm.process
        assert debug.run_id != run and debug.registers()['cpu_mode'] == 'real'
        loaded = debug.load_state(saved['artifact'])
        assert loaded['sha256'] == saved['sha256'] and loaded['checkpoint_epoch'] == 1
        receiver = debug.vm.process
        assert fresh.poll() is not None and receiver is not fresh and receiver.poll() is None
        restored = [_window(debug, cut)]
        for stage in range(cut + 1, 5):
            stop(debug, STOPS[stage])
            restored.append(_window(debug, stage))
        verify_continuation(original, restored, cut)
    assert receiver.poll() is not None
    assert digest(disk['image']) == disk['prepared_sha256']
    record_property('client_sha256', sha256(client).hexdigest())
    record_property('ems_frame', hex(original[0]['frame']))
    record_property('checkpoint_sha256', saved['sha256'])
    record_property('checkpoint_stage', cut)
    record_property('page1_sha256', original[0]['sha256'])
    record_property('page0_sha256', original[1]['sha256'])
    record_property('returned_pages', len(original[2]['pages']))
    record_property('released_stage', restored[-1]['stage'])
    record_property('owners_reaped', 3)
