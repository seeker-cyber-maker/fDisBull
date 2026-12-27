"""Real XMS gate transitions on a private DOS boot with a supplied HimemX driver."""
import struct

import pytest

from fdisbull.project import Project
from fdisbull.qemu_dos import prepare_dos_profile
from support.dos_memory_services import xms_a20_client
from support.dos_process_fixture import BASELINE_BATCH, BASELINE_CONFIG, digest, prepare_dos_baseline
from test_qemu_dos_memory_services_native import required_path, stop
from test_qemu_dos_process_native import process_runtime, read_bytes


@pytest.mark.parametrize('checkpoint_stage', [1, 7], ids=['off', 'nested'])
@pytest.mark.parametrize('method', ['BIOS', 'PORT92'])
def test_native_himemx_local_gate_restore(tmp_path, process_runtime, method, checkpoint_stage, record_property):
    runtime = process_runtime
    driver = required_path('FDISBULL_HIMEMX_EXE')
    checkpoint = required_path('FDISBULL_QEMU_IMG')
    record_property('qemu_sha256', digest(runtime['executable']))
    record_property('himemx_sha256', digest(driver))
    config = f'SWITCHES=/F\r\nDOS=LOW\r\nDEVICE=\\HIMEMX.EXE /METHOD:{method}\r\n'
    nested = checkpoint_stage == 7
    client = xms_a20_client(tmp_path, runtime['nasm'], nested=nested)
    stages = (0, 1, 2, 3, 7, 4, 5, 6) if nested else tuple(range(7))
    split = stages.index(checkpoint_stage) + 1
    disk = prepare_dos_baseline(
        runtime['boot_image'], tmp_path / 'xms-a20.img', runtime['mcopy'],
        config=config.encode('ascii') + BASELINE_CONFIG, batch=BASELINE_BATCH + b'A:\\GATE.COM\r\n',
        extra_files={'HIMEMX.EXE': driver.read_bytes(), 'GATE.COM': client})
    record_property('boot_sha256', disk['source_sha256'])
    database = tmp_path / 'gate.fdb'
    options = dict(backend='qemu-dos', qemu_transport='pipe', qemu_firmware=runtime['firmware'],
                   guest_profile=prepare_dos_profile(disk['image']), qemu_checkpoint_tool=str(checkpoint))

    def observe(debug, index, *, resume=False):
        pc = 0x71254 if index == 7 else (0x71244 if index % 2 else 0x71234)
        if not resume:
            stop(debug, pc)
        regs = debug.registers()
        assert int(regs['linear_pc'], 16) == pc and regs['cpu_mode'] == 'real'
        raw = read_bytes(debug, 0x71200, 24)
        (magic, query, err, low, saved, marker, first, second, prior, prior_err,
         stage, result, status, query_ah) = struct.unpack('<4sBB6HBBHBB', raw)
        assert magic == b'XM20' and stage == index, raw.hex()
        assert prior_err == 0 and prior in (0, 1)
        assert 0x500 <= low < 0xf000 and len({first, saved, marker}) == 3
        enabled = index in (0, 3, 4, 7)
        detail = (index, prior, result, status, query, err, query_ah, regs['address_state']['a20'])
        assert (result, status) == ((0, 0x94) if index == 4 else (1, 0)), detail
        assert (query, query_ah, err) == (int(enabled), 0, 0), detail
        assert regs['address_state']['a20'] is enabled, detail
        assert read_bytes(debug, low, 2) == struct.pack('<H', first)
        assert read_bytes(debug, low + 0x100000, 2) == struct.pack('<H', saved if index in (5, 6) else marker)
        assert second == (marker if enabled else first)
        return raw

    with Project.create(database, disk['image'], arch='x86', bits=32, base=0x7c00, entry=0x7c00) as project, \
            project.debugger(runtime['executable'], tmp_path, **options) as debug:
        owner, run = debug.vm.process, debug.run_id
        states = {i: observe(debug, i) for i in stages[:split]}
        saved = debug.save_state()
        assert saved['metadata']['registers']['address_state']['a20'] is nested
        for i in stages[split:]:
            states[i] = observe(debug, i)
        assert all(s[6:14] == states[0][6:14] for s in states.values())
    assert owner.poll() is not None

    with Project(database) as project, project.debugger(runtime['executable'], tmp_path, **options) as debug:
        fresh = debug.vm.process
        assert debug.run_id != run
        restored = debug.load_state(saved['artifact'])
        assert restored['sha256'] == saved['sha256']
        assert restored['checkpoint_epoch'] == 1 and fresh.poll() is not None
        receiver = debug.vm.process
        assert observe(debug, checkpoint_stage, resume=True) == states[checkpoint_stage]
        cold = {i: observe(debug, i) for i in stages[split:]}
        assert cold == {i: states[i] for i in stages[split:]}
    assert receiver.poll() is not None
    assert digest(runtime['boot_image']) == disk['source_sha256']
    assert digest(disk['image']) == disk['prepared_sha256']
    record_property('xms_prior_a20', states[0][16])
    record_property('xms_gate_sequence', ''.join(str(states[i][4]) for i in stages))
    record_property('xms_checkpoint_stage', checkpoint_stage)
    record_property('xms_cold_inner_release', cold[4][20:23].hex())
    record_property('xms_cold_outer_release', cold[5][20:23].hex())
    record_property('xms_cold_gate_sequence', ''.join(str(cold[i][4]) for i in stages[split:]))
    record_property('xms_local_release', states[4][20:23].hex())
