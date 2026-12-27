"""Host checks of the local stopped-register projection on a native-boundary peer."""
from types import SimpleNamespace

import pytest

from fdisbull.dos_memory import machine_address_state
from fdisbull.dosbox_rpc import DebuggerError
from fdisbull.qemu_register_rpc import register_rpc
from fdisbull.qemu_session_revision import SessionRevision
from fdisbull.runtime_observations import _memory_context
from test_qemu_dos_async_resume import owned


_BANK = dict(eax='0x89abcdef', ebx='0x1', ecx='0x2', edx='0x3', esi='0x4', edi='0x5',
             ebp='0x6', esp='0xfffe', eip='0x100', eflags='0x202', cs='0x2000', ds='0x2100',
             es='0x2200', ss='0x2000', fs='0x0', gs='0xff00', st0=None, cr0='0x10', cr3='0x0', cr4='0x0')
_MONITOR = ('EIP=00000100 EFL=00000202 A20=1\nCR0=00000010 CR3=00000000 CR4=00000000 EFER=00000000\n'
            'CS =2000 00020000 0000ffff 00009b00\nSS =2000 00020000 0000ffff 00009300\n'
            'DS =2100 00021000 0000ffff 00009300\nES =2200 00022000 0000ffff 00009300\n'
            'FS =0000 00000000 0000ffff 00009300\nGS =ff00 000ff000 0000ffff 00009300\n')


def test_single_native_read_preserves_original_bank(owned, monkeypatch):
    peer = owned.peer
    original = peer.call
    reads = []

    def monitor(command, *args, **kwargs):
        result = original(command, *args, **kwargs)
        return _MONITOR if command == 'human-monitor-command' else result

    def registers():
        reads.append(True)
        return dict(_BANK)

    monkeypatch.setattr(peer, 'call', monitor)
    monkeypatch.setattr(peer, 'registers', registers)
    with owned.vm.lock:
        result = register_rpc(owned.session, {})
    assert reads == [True]
    assert [name for name, _, _ in peer.commands] == ['query-status', 'human-monitor-command']
    assert result['native_result']['registers'] == _BANK
    assert result['general']['eax'] == '0x89ABCDEF'
    assert result['segments']['gs'] == '0xFF00'
    assert result['flags'] == '0x00000202' and result['instruction_pointer'] == '0x00000100'
    assert result['session_id'] == owned.session.session_id
    assert result['state_revision'] == owned.vm.session_revision.snapshot()['state_revision']
    peer.running = True
    with pytest.raises(ValueError, match='Pause'):
        register_rpc(owned.session, {})
    assert reads == [True]


@pytest.fixture
def sample():
    native = dict(context='machine', architecture='i386', registers=dict(_BANK),
                  **machine_address_state(_BANK, _MONITOR))
    native['address_state']['machine_vcpus'] = 1
    vm = SimpleNamespace(session_revision=SessionRevision())
    return SimpleNamespace(vm=vm, registers=lambda: native), native


def test_exact_wide_register_aliases_only(sample):
    session, native = sample
    native['architecture'] = 'i386:x86-64'
    bank = native['registers']
    for name in tuple(bank):
        if name.startswith('e') and name != 'es':
            bank['r' + name[1:]] = bank.pop(name)
    assert register_rpc(session, {})['general']['eax'] == '0x89ABCDEF'
    assert 'eax' not in bank
    bank['eax'] = '0x1234'
    with pytest.raises(DebuggerError):
        register_rpc(session, {})
    del bank['eax']
    bank['rax'] = '0x189abcdef'
    with pytest.raises(DebuggerError):
        register_rpc(session, {})


@pytest.mark.parametrize('field,value', [
    ('registers.eax', None), ('registers.esp', True), ('registers.eflags', '0x402'),
    ('registers.gs', '0x10000'), ('registers.rip', '0x100'), ('registers.eip', '0x101'),
    ('address_state.a20', None), ('address_state.a20', 1), ('address_state.code_bits', 16.0),
    ('registers.cr0', '0x11'), ('registers.cr3', '0x1234'), ('registers.cr4', '0x10'),
    ('address_state.control.CR3', None), ('address_state.control.CR4', '0x100000000'),
    ('architecture', 'arm'), ('cpu_mode', 'v86'), ('address_state.cpu_mode', 'protected'),
    ('address_state.paging', True), ('address_state.machine_vcpus', 2),
    ('address_state.register_context_match', None), ('address_state.stack_bits', 32),
    ('address_state.segments.ds.selector', '0x1000'), ('linear_pc', '0x100'),
])
def test_incomplete_or_conflicting_data_refused(sample, field, value):
    session, native = sample
    *keys, last = field.split('.')
    target = native
    for key in keys:
        target = target[key]
    target[last] = value
    with pytest.raises(DebuggerError):
        register_rpc(session, {})


def test_bad_request_precedes_io_and_revision_change_never_retries(sample):
    session, native = sample
    reads = []

    def changed():
        reads.append(True)
        session.vm.session_revision.effect()
        return native

    session.registers = changed
    for params in (True, [], {'cpu': 0}, {'register': 'eax'}):
        with pytest.raises(ValueError):
            register_rpc(session, params)
    assert not reads
    with pytest.raises(DebuggerError, match='session changed'):
        register_rpc(session, {})
    assert reads == [True]


@pytest.mark.parametrize('a20', [True, False])
def test_address_context_pins_observed_gate_and_controls(sample, a20):
    session, native = sample
    native['address_state']['a20'] = a20
    native['address_state']['control']['CR3'] = '0xabc000'
    del native['registers']['cr3']  # XML bank without CR3, still available via HMP.
    result = register_rpc(session, {})
    assert result['code_bits'] == result['stack_bits'] == 16
    assert result['address_context'] == dict(cpu_mode='real', code_bits=16, stack_bits=16,
        paging_enabled=False, a20_enabled=a20, cr0='0x00000010', cr3='0x00ABC000', cr4='0x00000000')
    status = dict(observation_cpu_mode=result['cpu_mode'],
                  observation_address_context=result['address_context'])
    assert _memory_context(status, 'linear') == dict(space='linear', cpu_mode='real',
        paging_enabled=False, a20_enabled=a20)


@pytest.mark.parametrize('cr0', ['0x11', '0x80000010'])
def test_real_mode_must_agree_with_cr0(sample, cr0):
    session, native = sample
    native['address_state']['control']['CR0'] = native['registers']['cr0'] = cr0
    with pytest.raises(DebuggerError, match='CR0'):
        register_rpc(session, {})
