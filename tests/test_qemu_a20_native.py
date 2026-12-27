"""Cold restore of the real-mode PC A20 gate via direct port control and BIOS on a disposable raw floppy."""
import os
from pathlib import Path
import shutil
import struct

import pytest

from fdisbull.project import Project
from support.dos_memory_services import a20_boot_sector, check_a20_bios_status
from support.dos_process_fixture import digest


def inputs():
    names = ('FDISBULL_QEMU_DOS', 'FDISBULL_QEMU_DOS_FIRMWARE', 'FDISBULL_QEMU_IMG')
    paths = {name: os.environ.get(name) for name in names}
    paths['NASM'] = os.environ.get('NASM') or shutil.which('nasm')
    missing = [name for name, value in paths.items() if not value]
    if missing:
        message = 'A20 probe requires ' + ', '.join(missing)
        if os.environ.get('FDISBULL_REQUIRE_QEMU_DOS') == '1':
            pytest.fail(message)
        pytest.skip(message)
    return {name: Path(value).resolve(strict=True) for name, value in paths.items()}


# Gate state, physical low word, physical high word. A guest read at
# FFFF:8010 must see low when closed and high when open.
EXPECTED = (
    (True,  0x1357, 0x2468),
    (False, 0x1357, 0x2468),
    (False, 0x1357, 0x2468),
    (False, 0xb10c, 0x2468),
    (True,  0xb10c, 0x2468),
    (True,  0xb10c, 0x2468),
    (True,  0xb10c, 0x4d2e),
    (False, 0xb10c, 0x4d2e),
)


def observe(debug, index, pc, report, bios):
    registers = debug.registers()
    state = registers['address_state']
    assert int(registers['linear_pc'], 16) == pc
    assert registers['cpu_mode'] == 'real' and state['paging'] is False

    def physical(address, size):
        return bytes.fromhex(debug.memory(address, length=size, space='physical')['hex'])

    stage, readback, first, second = struct.unpack('<BBHH', physical(report, 6))
    low = int.from_bytes(physical(0x8000, 2), 'little')
    high = int.from_bytes(physical(0x108000, 2), 'little')
    enabled, expected_low, expected_high = EXPECTED[index]
    observed = (stage, readback, first, second, state['a20'], low, high)
    assert stage == index, observed
    if bios:
        status = physical(report + 6, 8)
        methods = check_a20_bios_status(status, readback, enabled)
        observed += (methods, status.hex())
    else:
        assert readback & 3 == int(enabled) * 2, observed
    assert state['a20'] is enabled, observed
    assert (low, high) == (expected_low, expected_high), observed
    assert (first, second) == (low, high if enabled else low), observed
    return observed


@pytest.mark.parametrize('save_at', [1, 4], ids=['off', 'on'])
def test_native_a20_alias_and_cold_restore(tmp_path, save_at, record_property):
    exercise(tmp_path, save_at, record_property, bios=False)


@pytest.mark.parametrize('save_at', [1, 4], ids=['off', 'on'])
def test_native_bios_a20_alias_and_cold_restore(tmp_path, save_at, record_property):
    exercise(tmp_path, save_at, record_property, bios=True)


def exercise(tmp_path, save_at, record_property, *, bios):
    runtime = inputs()
    executable = runtime['FDISBULL_QEMU_DOS']
    sector, report, stops = a20_boot_sector(tmp_path, runtime['NASM'], bios=bios)
    boot = tmp_path / 'a20.img'
    boot.write_bytes(sector.ljust(1440 * 1024, b'\0'))
    original = digest(boot)
    record_property('boot_sha256', original)
    record_property('qemu_sha256', digest(executable))
    database = tmp_path / 'a20.fdb'
    options = dict(backend='qemu-dos', qemu_transport='pipe',
                   qemu_firmware=str(runtime['FDISBULL_QEMU_DOS_FIRMWARE']),
                   qemu_checkpoint_tool=str(runtime['FDISBULL_QEMU_IMG']))

    def advance(debug, index):
        pc = stops[index]
        bp = debug.breakpoint(pc)['breakpoint_id']
        stop = debug.run(timeout_ms=15000)
        assert stop['outcome'] == 'breakpoint' and bp in stop['session']['stop_reason']['breakpoint_ids'], stop
        debug.delete_breakpoint(bp)
        return observe(debug, index, pc, report, bios)

    with Project.create(database, boot, arch='x86', bits=32, base=0x7c00, entry=0x7c00) as project, \
            project.debugger(executable, tmp_path, **options) as debug:
        run, owner = debug.run_id, debug.vm.process
        states = [advance(debug, i) for i in range(save_at + 1)]
        saved = debug.save_state()
        assert saved['metadata']['registers']['address_state']['a20'] is EXPECTED[save_at][0]
        states.extend(advance(debug, i) for i in range(save_at + 1, len(stops)))
    assert owner.poll() is not None

    with Project(database) as project, project.debugger(executable, tmp_path, **options) as debug:
        fresh = debug.vm.process
        assert run != debug.run_id
        loaded = debug.load_state(saved['artifact'])
        assert fresh.poll() is not None and loaded['checkpoint_epoch'] == 1
        assert loaded['sha256'] == saved['sha256']
        receiver = debug.vm.process
        assert observe(debug, save_at, stops[save_at], report, bios) == states[save_at]
        for index in range(save_at + 1, len(stops)):
            assert advance(debug, index) == states[index]
    assert receiver.poll() is not None
    assert digest(boot) == original
    record_property('a20_sequence', ''.join(str(int(s[4])) for s in states))
    record_property('cold_observations', len(stops) - save_at)
    if bios:
        record_property('bios_support_bx', hex(states[0][7]))
        record_property('bios_query_sequence', ''.join(str(s[1]) for s in states))
        record_property('bios_status_bytes', ','.join(s[8] for s in states))
