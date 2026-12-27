"""Observe the guest PDPT directly, without LE binding or a host page walk."""
import hashlib
import os
from pathlib import Path

import pytest

from fdisbull.project import Project
from support.le_remap_qemu import pae_cpu_context
from support.le_translation_native import integer
from test_qemu_dos_process_native import launch_options, process_runtime
from test_qemu_le_remap_tracking_native import prepare


@pytest.mark.parametrize('paging_mode', ['pae-4k', 'pae-2m'])
def test_native_pdpte_accessed_transition(tmp_path, process_runtime, paging_mode, record_property):
    cfg = prepare(tmp_path, process_runtime, paging_mode)
    source = Path(cfg['source'])
    executable = process_runtime['executable']
    digest = hashlib.sha256(executable.read_bytes()).hexdigest()
    record_property('qemu_sha256', digest)
    # Locate the unique OR EAX,PG / MOV CR0,EAX / JMP SHORT +0 in the
    # authored MZ bootstrap. No instructions in this interval store to RAM.
    bootstrap = source.read_bytes()[64:1024]
    switch = bytes.fromhex('0d00000080 0f22c0 eb00')
    assert bootstrap.count(switch) == 1
    options = launch_options(process_runtime, {'image': tmp_path / 'boot.img'},
                             qemu_checkpoint_tool=os.environ.get('FDISBULL_QEMU_IMG'))
    with Project.create(tmp_path / 'probe.fdb', source, image='mz') as project, project.debugger(
            executable, source.parent, **options) as debug:
        start = integer(debug.registers()['linear_pc'])
        switch_pc = start + bootstrap.index(switch) + 5
        remote = debug.vm.debugger()

        def stop_at(pc):
            bp = debug.breakpoint(pc)['breakpoint_id']
            stop = debug.run(timeout_ms=10000)
            assert stop['outcome'] == 'breakpoint' and bp in stop['session']['stop_reason']['breakpoint_ids']
            debug.delete_breakpoint(bp)
            regs = debug.registers()
            assert integer(regs['linear_pc']) == pc
            cpu = pae_cpu_context(regs)
            assert cpu['mode'] == 'protected' and cpu['cr3'] == 0x300000 and cpu['cr4'] & 0x20
            pdpt = remote.memory(cpu['cr3'], 32, space='physical')
            assert pdpt[8:] == bytes(24)
            return cpu, int.from_bytes(pdpt[:8], 'little')

        before, initial = stop_at(switch_pc)
        assert not before['paging'] and initial == 0x301001
        assert remote.memory(switch_pc, 5, space='physical') == switch[5:]
        after, accessed = stop_at(switch_pc + 5)
        assert after['paging'] and after['cr0'] == before['cr0'] | (1 << 31)
        assert accessed == initial | 0x20
        record_property('pdpte_transition', f'{initial:#x}->{accessed:#x}')
        entry, retained = stop_at(cfg['start_pc'])
        assert entry['cs'] == cfg['start_cs'] and retained == accessed
    assert hashlib.sha256(executable.read_bytes()).hexdigest() == digest
