"""QEMM DOS launch and return require coherent, selected virtual 8086 observations."""
from types import SimpleNamespace

import pytest

from fdisbull.dos_memory import machine_address_state
from fdisbull.dosbox_rpc import DebuggerError
from fdisbull.qemu_dos_process import QemuDOSProcessSession
from fdisbull.qemu_dos_v86 import exec_context
from fdisbull.qemm_runtime import PROFILE


@pytest.fixture
def boundary():
    profile = dict(profile=PROFILE, memory_manager=dict(configured='qemm'), profile_sha256='a' * 64)
    registers = dict(eip='0x100', eflags='0x23202', cs='0x2000', ds='0x2100', es='0x2100',
                     ss='0x2300', fs='0x0', gs='0xff00', cr0='0x80000011', cr3='0x115000',
                     cr4='0x10', efer='0x0')
    monitor = ('EIP=00000100 EFL=00023202 A20=1\n'
               'CR0=80000011 CR3=00115000 CR4=00000010 EFER=00000000\n')
    for k in ('cs', 'ss', 'ds', 'es', 'fs', 'gs'):
        value = int(registers[k], 16)
        monitor += f'{k.upper()} ={value:04x} {value << 4:08x} 0000ffff 0000f300\n'
    native = dict(context='machine', architecture='i386', registers=registers,
                  **machine_address_state(registers, monitor))
    native['address_state']['machine_vcpus'] = 1
    return profile, native


def test_only_observed_selected_v86_boundaries(boundary):
    profile, native = boundary
    assert exec_context(profile, native, 0x2000, 0x100) == dict(
        profile_sha256='a' * 64, cpu_mode='v86', paging_mode='legacy-32',
        cr0='0x80000011', cr3='0x115000', cr4='0x10')
    assert exec_context(None, dict(cpu_mode='real'), 0, 0) is None
    for other in (None, {}, dict(profile, profile_sha256=''), dict(profile, memory_manager=None),
                  dict(profile, profile='other'), dict(profile, memory_manager=dict(configured='unknown'))):
        with pytest.raises(DebuggerError):
            exec_context(other, native, 0x2000, 0x100)
    # The same linear PC at a different CS:IP is not an observed helper.
    with pytest.raises(DebuggerError):
        exec_context(profile, native, 0x1fff, 0x110)


@pytest.mark.parametrize(('path', 'value'), [
    ('cpu_mode', 'protected'), ('context', 'other'), ('architecture', None),
    ('address_state.machine_vcpus', True), ('address_state.machine_vcpus', 2),
    ('address_state.register_context_match', False), ('address_state.a20', False),
    ('address_state.paging', False), ('address_state.paging_mode', 'pae'),
    ('address_state.code_bits', 32), ('address_state.stack_bits', 32),
    ('address_state.segment_semantics', 'selector'), ('address_state.control.CR3', '0x0'),
    ('address_state.control.CR4', '0x20'), ('address_state.control.CR0', '0x11'),
    ('address_state.control.EFER', '0x400'), ('address_state.flags', '0x3202'),
    ('address_state.segments.cs.base', '0x0'), ('address_state.segments.es.limit', '0xffffff'),
    ('address_state.segments.ss.selector', '0x3600'), ('address_state.segments.fs', {}),
    ('registers.ds', '0x0'), ('registers.gs', '-1'), ('registers.cr0', '0x80000001'),
    ('registers.eflags', '0x202'), ('registers.eip', '0x101'), ('registers.rip', '0x100000100'),
    ('linear_pc', '0x20101'), ('instruction_pointer', '0x101'),
])
def test_inconsistent_v86_is_refused(boundary, path, value):
    profile, native = boundary
    *parts, field = path.split('.')
    target = native
    for part in parts:
        target = target[part]
    target[field] = value
    with pytest.raises(DebuggerError):
        exec_context(profile, native, 0x2000, 0x100)


def test_callback_rejects_new_translation_context_before_reading_report(boundary):
    profile, native = boundary
    context = exec_context(profile, native, 0x2000, 0x100)
    owner = SimpleNamespace(guest_profile=profile, _process=dict(v86_context=context),
                            _ready=dict(helper_segment=0x2000, exit_wait_ip=0x100))
    native['address_state']['control']['CR3'] = native['registers']['cr3'] = '0x120000'
    for registers in (native, dict(native, cpu_mode='real')):
        with pytest.raises(DebuggerError, match='helper callback context'):
            QemuDOSProcessSession._observe_return(owner, dict(registers=registers))
