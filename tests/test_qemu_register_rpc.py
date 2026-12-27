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


@pytest.fixture
def mapped_registers(owned, monkeypatch):
    from copy import deepcopy
    import struct
    from fdisbull.qemu_dos_process import observe_mcbs
    from test_qemu_trace_identity import metadata
    s, p = owned.session, owned.peer
    p.ram[0x10000:0x10005] = struct.pack('<BHH', ord('M'), 0, 0xffe)
    p.ram[0x1fff0:0x1fff5] = struct.pack('<BHH', ord('Z'), 0x2000, 0x1000)
    p.ram[0x20000:0x20002] = b'\xcd\x20'
    p.ram[0x20016:0x20018] = struct.pack('<H', 0x1800)
    p.ram[0x20100:0x20106] = bytes.fromhex('90b8254ccd21')
    s.metadata = metadata(s.project, run=s.run_id, segment=0x2000)
    s.metadata['process'].update(allocation=observe_mcbs(s._read, 0x1000)[1],
                                 parent_psp_segment=0x1800, capture_epoch=s._runtime_epoch)
    s._process = deepcopy(s.metadata['process'])
    p.reads.clear()
    original = p.call
    def monitor(command, *args, **kwargs):
        result = original(command, *args, **kwargs)
        return _MONITOR if command == 'human-monitor-command' else result
    owned.register_reads = 0
    def registers():
        owned.register_reads += 1
        return dict(_BANK)
    monkeypatch.setattr(p, 'call', monitor)
    monkeypatch.setattr(p, 'registers', registers)
    return owned


def test_public_dos_registers_qualify_only_the_current_instruction(mapped_registers):
    o = mapped_registers
    s, p = o.session, o.peer
    raw = s.registers()
    assert raw['registers'] == _BANK and 'general' not in raw and not p.reads
    projected = s.call('state.get_registers')
    assert 'project_address' not in projected and not p.reads
    before = o.register_reads
    result = s.registers(view='dos')
    assert o.register_reads == before + 1 and not p.requests
    assert result['native_result'] == raw
    assert result['cs'] == '0x2000' and result['ip'] == '0x00000100'
    assert result['project_address'] == hex(s.project.regions(1)[0].start)
    assert result['project_mapping']['qualified'] and result['project_mapping']['instruction_size'] == 1
    assert result['project_mapping']['capture_epoch'] == s._runtime_epoch
    assert result['general'] == projected['general'] and result['segments'] == projected['segments']
    assert not s.closed


@pytest.mark.parametrize('reason', ['other-code', 'partial', 'retired', 'layers', 'task', 'changed-cs'])
def test_dos_registers_keep_the_cpu_when_source_is_unavailable(mapped_registers, reason, monkeypatch):
    o = mapped_registers
    s, p = o.session, o.peer
    mapping = s._process['source_mapping']
    if reason == 'other-code':
        p.ram[0x20100] = 0x91
    elif reason == 'partial':
        mapping['live_ranges'].clear()
    elif reason == 'retired':
        mapping['live'] = False
    elif reason == 'layers':
        s._layer_active = [object()]
    elif reason == 'task':
        s._dos_task_binding = {'current': True}
    else:
        previous = p.call
        def hidden_base(*args, **kwargs):
            value = previous(*args, **kwargs)
            return value.replace('2000 00020000', '2000 00020100') if isinstance(value, str) else value
        monkeypatch.setattr(p, 'call', hidden_base)
    result = s.registers(view='dos')
    assert result['project_address'] is None and not result['project_mapping']['qualified']
    assert result['project_mapping']['reason'] and result['general']['eax'] == '0x89ABCDEF'
    assert o.register_reads == 1 and not p.requests
    if reason != 'other-code':
        assert not p.reads


@pytest.mark.parametrize('failure', ['mcb', 'psp', 'epoch', 'revision', 'identity', 'live-map'])
def test_dos_register_projection_refuses_an_uncertain_owner_without_retry(mapped_registers, failure):
    o = mapped_registers
    s, p = o.session, o.peer
    if failure == 'mcb':
        p.ram[0x1fff1] ^= 1
    elif failure == 'psp':
        p.ram[0x20016] ^= 1
    elif failure == 'identity':
        s._process['parent_psp_segment'] += 1
    else:
        def drift(address, length):
            if address != 0x20100:
                return
            if failure == 'revision':
                s.vm.session_revision.effect()
            elif failure == 'epoch':
                s._runtime_epoch += '-other'
            else:
                s._process['source_mapping']['live_ranges'].clear()
        p.on_memory = drift
    with pytest.raises((DebuggerError, ValueError)):
        s.registers(view='dos')
    assert o.register_reads == 1 and not p.requests and not s.closed


def _resize(p, fault):
    import struct
    # Keep the same primary MCB. DOS has split the final block in place.
    keep = {'truncated':0x10, 'growth':0x1050}.get(fault, 0x100)
    p.ram[0x1fff0:0x1fff5] = struct.pack('<BHH', ord('M'), 0x2001 if fault == 'wrong-owner' else 0x2000, keep)
    successor = 0x20000 + keep * 16
    p.ram[successor:successor+5] = struct.pack('<BHH', ord('Z'), 0, 0x800)
    p.ram[0x2002e:0x20032] = struct.pack('<HH', 0xff0 if fault == 'stack' else 0xf00, 0x2000)
    if fault == 'parent':
        p.ram[0x20016] ^= 1


@pytest.mark.parametrize('fault', ['truncated', 'stack', 'wrong-owner', 'parent', 'growth',
                                   'layer', 'epoch', 'source', 'task'])
def test_trace_revalidates_a_shrunken_image_at_every_stop(mapped_registers, fault, monkeypatch):
    from time import monotonic
    from fdisbull.qemu_dos_trace import _observe, _ownership
    from fdisbull.qemu_trace_identity import load_trace_binding

    s, p = mapped_registers.session, mapped_registers.peer
    monkeypatch.setattr(s, '_deadline', monotonic() + 5)
    binding = load_trace_binding(s.project, s.version['id'], s.metadata)
    _resize(p, None)
    # Epoch-only callers, including layer mutation, still require exact blocks.
    with pytest.raises(ValueError, match='allocation ownership'):
        _ownership(s, dict(capture_epoch=s._runtime_epoch))
    initial, _ = _observe(s, binding, 1)
    assert initial['source_qualification']['qualified']
    assert s._process['allocation']['paragraphs'] == 0x1000
    assert s.metadata['process']['allocation'] == s._process['allocation']
    assert mapped_registers.register_reads == 1
    _resize(p, fault)
    if fault == 'layer':
        monkeypatch.setattr(s, '_layer_active', ['test-layer'], raising=False)
    elif fault == 'epoch':
        monkeypatch.setattr(s, '_runtime_epoch', 'next')
    elif fault == 'source':
        s._process['source_mapping']['module_size'] += 1
    elif fault == 'task':
        monkeypatch.setattr(s, '_dos_task_views', {'foreign': {}}, raising=False)
    with pytest.raises((ValueError, DebuggerError)):
        _observe(s, binding, 2)
    assert not p.requests and not s.closed


@pytest.mark.parametrize('fault', [None, 'truncated', 'stack', 'wrong-owner', 'parent', 'growth'])
def test_register_view_requires_a_verified_shrink_and_saved_stack(mapped_registers, fault):
    s, p = mapped_registers.session, mapped_registers.peer
    _resize(p, fault)
    if fault:
        with pytest.raises((ValueError, DebuggerError)):
            s.registers(view='dos')
    else:
        assert s.registers(view='dos')['project_mapping']['qualified']
    assert mapped_registers.register_reads == 1 and not p.requests and not s.closed


def test_register_view_does_not_follow_a_replaced_channel_during_mcb_read(mapped_registers):
    s, p = mapped_registers.session, mapped_registers.peer
    original = p.socket
    def change(address, length):
        p.socket = object()
    p.on_memory = change
    try:
        with pytest.raises(DebuggerError):
            s.registers(view='dos')
        assert len(p.reads) == 1 and p.reads[0][0] == 0x10000
        assert mapped_registers.register_reads == 1 and not p.requests
    finally:
        p.socket = original


@pytest.mark.parametrize('view', [None, False, 0, 'DOS', 'project', [], {}])
def test_unknown_register_view_rejects_before_input_or_io(mapped_registers, view):
    o = mapped_registers
    with pytest.raises(ValueError, match='view'):
        o.session.registers(view=view)
    assert not o.register_reads and not o.peer.commands and not o.peer.reads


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
