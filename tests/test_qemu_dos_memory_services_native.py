"""Functional DOS memory service acceptance on private, driver-equipped boot disks."""
import os
from pathlib import Path
import struct

import pytest

from fdisbull.project import Project
from support.dos_memory_services import ems_client, hma_client, xms_client
from support.dos_process_fixture import BASELINE_BATCH, BASELINE_CONFIG, digest, prepare_dos_baseline
from test_qemu_dos_process_native import (
    assert_completion, create_project, launch_options, process_record, process_runtime, read_bytes,
)


def required_path(key):
    if not os.environ.get(key):
        if os.environ.get('FDISBULL_REQUIRE_QEMU_MEMORY_SERVICES') == '1':
            pytest.fail(f'Missing {key}')
        pytest.skip(f'Supply {key}')
    return Path(os.environ[key]).resolve(strict=True)


@pytest.fixture(autouse=True)
def record_inputs(process_runtime, record_property):
    record_property('qemu_sha256', digest(process_runtime['executable']))
    record_property('boot_sha256', digest(process_runtime['boot_image']))


def stop(debug, address):
    bp = debug.breakpoint(address)['breakpoint_id']
    result = debug.run(timeout_ms=15000)
    assert result['outcome'] == 'breakpoint', result
    assert bp in result['session']['stop_reason']['breakpoint_ids']
    debug.delete_breakpoint(bp)


def test_native_himemx_locked_block_survives_cold_restore(tmp_path, process_runtime, record_property):
    runtime = process_runtime
    driver = required_path('FDISBULL_HIMEMX_EXE')
    checkpoint = required_path('FDISBULL_QEMU_IMG')
    record_property('himemx_sha256', digest(driver))
    disk = prepare_dos_baseline(
        runtime['boot_image'], tmp_path / 'xms.img', runtime['mcopy'],
        config=b'SWITCHES=/F\r\nDEVICE=\\HIMEMX.EXE\r\n' + BASELINE_CONFIG,
        extra_files={'HIMEMX.EXE': driver.read_bytes()})
    code, offsets = xms_client(tmp_path, runtime['nasm'])
    payload = bytes((i * 73 + (i >> 3) + 19) & 255 for i in range(1024))
    options = launch_options(runtime, disk, qemu_checkpoint_tool=str(checkpoint))
    _, project = create_project(tmp_path, code)

    def locked_state(debug):
        state = read_bytes(debug, addr['stage'], 9)
        stage, version, handle, physical = struct.unpack('<BHHI', state)
        assert stage == 1 and version >= 0x0200 and handle
        assert physical >= 0x100000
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
        base = process_record(debug)['psp_segment'] * 16
        addr = {k: base + v for k, v in offsets.items()}
        assert read_bytes(debug, addr['source'], 1024) == payload
        stop(debug, addr['locked'])
        state = locked_state(debug)
        record_property('locked_block_hex', state.hex())
        artifact = debug.save_machine_state()['artifact']
        owner = debug.vm.process
        run = debug.run_id
        finish(debug)
    assert owner.poll() is not None

    with Project(tmp_path / 'program.fdb') as reopened, reopened.debugger(
            runtime['executable'], tmp_path, **options) as debug:
        fresh = debug.vm.process
        assert debug.run_id != run
        assert read_bytes(debug, addr['stage'], 1) == b'\0'
        restored = debug.load_machine_state(artifact, timeout_ms=60000)
        assert restored['machine_state_restored'] and fresh.poll() is not None
        assert not debug.dos_process_info()['source_mapping']['live']
        assert locked_state(debug) == state
        finish(debug)
        receiver = debug.vm.process
    assert receiver.poll() is not None
    assert digest(runtime['boot_image']) == disk['source_sha256']
    assert digest(disk['image']) == disk['prepared_sha256']


def test_native_xms_client_detects_absent_manager(tmp_path, process_runtime):
    runtime = process_runtime
    disk = prepare_dos_baseline(runtime['boot_image'], tmp_path / 'plain.img', runtime['mcopy'],
                                config=b'SWITCHES=/F\r\n' + BASELINE_CONFIG)
    code, _ = xms_client(tmp_path, runtime['nasm'])
    _, project = create_project(tmp_path, code)
    with project, project.debugger(runtime['executable'], tmp_path, **launch_options(runtime, disk)) as debug:
        process_record(debug)
        assert_completion(debug, debug.run(timeout_ms=15000), exit_code=0x50)
        owner = debug.vm.process
    assert owner.poll() is not None
    assert digest(runtime['boot_image']) == disk['source_sha256']


def test_native_jemmex_ems_remap_survives_cold_restore(tmp_path, process_runtime, record_property):
    from fdisbull.qemu_dos import prepare_dos_profile

    runtime = process_runtime
    driver = required_path('FDISBULL_JEMMEX_EXE')
    checkpoint = required_path('FDISBULL_QEMU_IMG')
    record_property('jemmex_sha256', digest(driver))
    client = ems_client(tmp_path, runtime['nasm'])
    disk = prepare_dos_baseline(
        runtime['boot_image'], tmp_path / 'ems.img', runtime['mcopy'],
        config=b'SWITCHES=/F\r\nDEVICE=\\JEMMEX.EXE NORAM\r\n' + BASELINE_CONFIG,
        batch=BASELINE_BATCH + b'A:\\EMS.COM\r\n',
        extra_files={'JEMMEX.EXE': driver.read_bytes(), 'EMS.COM': client})
    database = tmp_path / 'ems.fdb'
    options = dict(backend='qemu-dos', qemu_transport='pipe', qemu_firmware=runtime['firmware'],
                   guest_profile=prepare_dos_profile(disk['image']), qemu_checkpoint_tool=str(checkpoint))

    def virtual(debug, address, size):
        return bytes.fromhex(debug.memory(address, length=size, space='virtual')['hex'])

    def observe(debug, stage, seed=None):
        raw = virtual(debug, 0x71200, 12)
        magic, phase, error, psp, handle, segment = struct.unpack('<4sBBHHH', raw)
        assert magic == b'EMS1' and phase == stage and error == 0, raw.hex()
        registers = debug.registers()
        assert registers['cpu_mode'] == 'v86' and registers['address_state']['paging']
        assert 0 < psp < 0x6000 and 0xa000 <= segment <= 0xf000
        if seed is not None:
            expected = struct.pack('<8192H', *((seed + i * 257) & 65535 for i in range(8192)))
            assert virtual(debug, segment * 16, len(expected)) == expected
        return psp, handle, segment

    def finish(debug):
        stop(debug, 0x71244)
        assert observe(debug, 2, 0x1357) == identity
        stop(debug, 0x71234)
        assert observe(debug, 3, 0x2468) == identity
        stop(debug, 0x71254)
        assert observe(debug, 4) == identity

    with Project.create(database, disk['image'], arch='x86', bits=32, base=0x7c00, entry=0x7c00) as project, \
            project.debugger(runtime['executable'], tmp_path, **options) as debug:
        stop(debug, 0x71234)
        identity = observe(debug, 1, 0x2468)
        record_property('ems_frame_segment', hex(identity[2]))
        artifact = debug.save_state()['artifact']
        original, run = debug.vm.process, debug.run_id
        finish(debug)
    assert original.poll() is not None

    with Project(database) as reopened, reopened.debugger(runtime['executable'], tmp_path, **options) as debug:
        fresh = debug.vm.process
        assert debug.run_id != run and debug.registers()['cpu_mode'] == 'real'
        restored = debug.load_state(artifact)
        assert restored['checkpoint_epoch'] == 1 and fresh.poll() is not None
        assert observe(debug, 1, 0x2468) == identity
        finish(debug)
        receiver = debug.vm.process
    assert receiver.poll() is not None
    assert digest(runtime['boot_image']) == disk['source_sha256']
    assert digest(disk['image']) == disk['prepared_sha256']


def test_native_himemx_high_memory_a20_alias_control(tmp_path, process_runtime, record_property):
    runtime = process_runtime
    driver = required_path('FDISBULL_HIMEMX_EXE')
    record_property('himemx_sha256', digest(driver))
    disk = prepare_dos_baseline(
        runtime['boot_image'], tmp_path / 'hma.img', runtime['mcopy'],
        config=b'SWITCHES=/F\r\nDOS=LOW\r\nDEVICE=\\HIMEMX.EXE\r\n' + BASELINE_CONFIG,
        extra_files={'HIMEMX.EXE': driver.read_bytes()})
    code, offsets = hma_client(tmp_path, runtime['nasm'])
    _, project = create_project(tmp_path, code)
    with project, project.debugger(runtime['executable'], tmp_path, **launch_options(runtime, disk)) as debug:
        base = process_record(debug)['psp_segment'] * 16
        stop(debug, base + offsets['written'])
        report = base + offsets['report']
        prior, enabled, address, low, old_high, marker = struct.unpack('<6H', read_bytes(debug, report, 12))
        assert prior in (0, 1) and enabled == 1
        assert 0x500 <= address < 0xf000 and len({low, old_high, marker}) == 3
        assert read_bytes(debug, address, 2) == struct.pack('<H', low)
        assert read_bytes(debug, address + 0x100000, 2) == struct.pack('<H', marker)
        stop(debug, base + offsets['released'])
        after, result, error = struct.unpack('<HHB', read_bytes(debug, report + 12, 5))
        record_property('a20_status', f'{prior}->{enabled}->{after}')
        record_property('a20_local_disable', f'AX={result:#x},BL={error:#x}')
        # HimemX decrements the local lock count before reporting 94h if
        # A20 remains enabled. Accept that result only for an already-open
        # gate and a fresh matching query. Never force the global gate off.
        assert after == prior
        assert (result, error) == ((0, 0x94) if prior else (1, 0))
        assert read_bytes(debug, address + 0x100000, 2) == struct.pack('<H', old_high)
        assert_completion(debug, debug.run(timeout_ms=15000), exit_code=42)
        owner = debug.vm.process
    assert owner.poll() is not None
    assert digest(runtime['boot_image']) == disk['source_sha256']
