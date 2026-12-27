"""A private component-backed workspace can fork only before arming a save witness."""
import struct

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import assemble, digest
from test_qemu_dos_fork_native import CHILD_EAX, PROGRAM, _states, owners
from test_qemu_dos_process_native import assert_completion, number, process_record, read_bytes
from test_qemu_dos_save_stop_native import _runtime


def test_versioned_runtime_fork_refuses_armed_save_without_touching_parent(tmp_path, owners, record_property):
    runtime = _runtime()
    source = assemble(tmp_path, 'progress', PROGRAM, runtime['NASM'])
    _, counter = struct.unpack('<HH', source[-4:])
    game = tmp_path / 'game'
    game.mkdir()
    binary = game / 'SCORE.COM'
    binary.write_bytes(source)
    keeps = tmp_path / 'keeps'
    keeps.mkdir()
    exe = runtime['qemu']
    launch = dict(backend='qemu-dos', dos_mcopy=runtime['FDISBULL_QEMU_DOS_MCOPY'],
                  qemu_transport='pipe', qemu_firmware=runtime['FDISBULL_QEMU_DOS_FIRMWARE'],
                  qemu_checkpoint_tool=runtime['FDISBULL_QEMU_IMG'], boot_timeout_ms=180000,
                  freedos_runtime=runtime['FDISBULL_FREEDOS_RUNTIME'])
    database = tmp_path / 'progress.fdb'
    with Project.create(database, binary, image='com') as project:
        with project.debugger(exe, game, **launch) as live:
            base = number(process_record(live)['source_mapping']['runtime_base'])
            regs = live.registers()
            bank = regs['registers']
            eax = int(bank['rax' if 'rax' in bank else 'eax'], 16) & 0xffffffff
            assert read_bytes(live, base + counter, 2) == b'\x07\x00'
            options = dict(launch, memory=[dict(address=project.regions(1)[0].start + counter,
                                                expected_hex='0700', data_hex='0800')],
                           registers={'eax': dict(expected=eax, value=CHILD_EAX)})
            original = live.save_state('before.qcow2')
            child = project.debug_fork_state(original['artifact'], exe, game, **options)
            assert child['metadata']['workspace_state_present'] is True
            assert child['metadata']['derivation']['parent_sha256'] == original['sha256']
            assert child['metadata']['derivation']['virtual_ns'] is None
            live.workspace_keep_policy('SAVE.DAT', keeps, mode='save', safe_stop=True)
            armed = live.save_state('armed.qcow2')
            states = _states(project)
            before = len(owners)
            with pytest.raises(ValueError, match='active DOS save witness'):
                project.debug_fork_state(armed['artifact'], exe, game, **options)
            assert len(owners) > before and all(proc.poll() is not None for proc in owners[before:])
            assert _states(project) == states
            assert not live._dos_save_witness.get('host_fault')
            assert live.registers() == regs and read_bytes(live, base + counter, 2) == b'\x07\x00'
            assert live.vm.process.poll() is None and not list(keeps.iterdir())
        with project.debugger(exe, game, **launch) as fresh:
            assert fresh.load_state(child['artifact'])['source_binding_restored']
            assert_completion(fresh, fresh.run(timeout_ms=15000), exit_code=42)
    assert binary.read_bytes() == source and not list(keeps.iterdir())
    record_property('producer_sha256', digest(exe))
    record_property('parent_sha256', original['sha256'])
    record_property('child_sha256', child['sha256'])
    record_property('refused_sha256', armed['sha256'])
    record_property('reaped_owners', len(owners))
