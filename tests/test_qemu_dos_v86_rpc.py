"""Cross-page stopped QEMM RPC reads with an authored native boundary."""
import base64
from copy import deepcopy
import hashlib
import struct

import pytest

from fdisbull.qemu_dos_v86 import exec_context
from fdisbull.qemu_session_revision import session_revision
from test_qemu_dos_v86 import boundary
from test_qemu_dos_source_admission import owned
from test_qemu_runtime_memory import ram


REQUEST = dict(address=dict(space='segmented', segment='0x2000', offset='0x00000ffe'), length=5)
DATA = b'abcde'


@pytest.fixture
def selected(ram, boundary, monkeypatch):
    session = ram.session
    session.guest_profile, native = boundary
    native['registers'].update(eax='0x1', ebx='0x2', ecx='0x3', edx='0x4',
                               esi='0x5', edi='0x6', ebp='0x7', esp='0xfffe')
    session._channel = object()
    session._process['v86_context'] = exec_context(session.guest_profile, native, 0x2000, 0x100)
    session._process['source_mapping'].update(live=False, live_ranges=[])
    ram.native, ram.requests = native, []
    ram.reads = {
        ('physical', 0x115000): struct.pack('<I', 0x116007),
        ('physical', 0x116080): struct.pack('<I', 0x240007),
        ('physical', 0x116084): struct.pack('<I', 0x262007),
        ('physical', 0x240ffe): DATA[:2],
        ('physical', 0x262000): DATA[2:],
        ('virtual', 0x20ffe): DATA,
        ('physical', 0x20ffe): b'other',
    }

    def memory(address, *, length, space):
        ram.requests.append((space, address, length))
        data = ram.reads[space, address]
        if ram.after_read:
            ram.after_read(space, address)
        return dict(context='machine', address=hex(address), length=length, space=space, hex=data.hex())

    monkeypatch.setattr(session, 'registers', lambda: deepcopy(native))
    monkeypatch.setattr(session, 'memory', memory)
    return ram


def test_stopped_v86_receipts_are_separate_from_retained_bindings(selected):
    session = selected.session
    revision = session_revision(session.vm).snapshot()
    registers = session.call('state.get_registers')
    assert registers['general']['eax'] == '0x00000001'
    assert registers['cpu_mode'] == 'v86' and registers['address_context']['paging_enabled'] is True
    assert registers['address_context']['cr3'] == '0x00115000'
    result = session.call('memory.read', REQUEST)
    assert base64.b64decode(result['data_base64'], validate=True) == DATA
    assert result['observation_address_context']['cpu_mode'] == 'v86'
    assert result['page_readback']['passes'] == 2
    first, second = result['page_readback']['pages']
    assert first['physical'] == '0x240ffe' and first['length'] == 2
    assert second['physical'] == '0x262000' and second['length'] == 3
    assert selected.requests[:6] == selected.requests[7:] and selected.requests[6] == ('virtual', 0x20ffe, 5)
    raw = session.call('memory.read', dict(address=dict(space='physical', offset='0x00020ffe'), length=5))
    assert 'page_readback' not in raw and base64.b64decode(raw['data_base64']) == b'other'
    assert session_revision(session.vm).snapshot() == revision
    assert not session._process['source_mapping']['live'] and not selected.writes


@pytest.mark.parametrize('fault', [
    'missing-context', 'foreign-profile', 'other-map', 'wrong-cr0', 'unmapped', 'large-page',
    'device-table', 'device-page', 'short-physical', 'different-bytes', 'remap', 'permissions',
    'late-cr3', 'socket', 'revision',
])
def test_inconsistent_page_or_owner_refuses(selected, fault):
    session = selected.session
    state = selected.native['address_state']
    if fault == 'missing-context':
        del session._process['v86_context']
    elif fault == 'foreign-profile':
        session.guest_profile['profile_sha256'] = 'b' * 64
    elif fault == 'other-map':
        state['control']['CR3'] = selected.native['registers']['cr3'] = '0x156000'
    elif fault == 'wrong-cr0':
        state['control']['CR0'] = selected.native['registers']['cr0'] = '0x10'
    elif fault in ('unmapped', 'large-page', 'device-table'):
        pde = {'unmapped': 0, 'large-page': 0x87, 'device-table': 0xb8007}[fault]
        selected.reads['physical', 0x115000] = struct.pack('<I', pde)
    elif fault == 'device-page':
        selected.reads['physical', 0x116080] = struct.pack('<I', 0xc0007)
    elif fault == 'short-physical':
        selected.reads['physical', 0x262000] = b'cd'
    elif fault == 'different-bytes':
        selected.reads['virtual', 0x20ffe] = b'abcdf'
    else:
        def change(space, address):
            if space != 'virtual':
                return
            if fault == 'late-cr3':
                state['control']['CR3'] = selected.native['registers']['cr3'] = '0x119000'
            elif fault == 'revision':
                session_revision(session.vm).effect()
            elif fault == 'socket':
                selected.peer.socket = object()
            elif fault == 'permissions':
                selected.reads['physical', 0x116084] = struct.pack('<I', 0x262005)
            else:
                selected.reads['physical', 0x116084] = struct.pack('<I', 0x263007)
                selected.reads['physical', 0x263000] = DATA[2:]
        selected.after_read = change
    with pytest.raises(ValueError):
        session.call('memory.read', REQUEST)
    if fault in ('missing-context', 'foreign-profile', 'other-map', 'wrong-cr0'):
        assert not selected.requests
        with pytest.raises(ValueError):
            session.call('state.get_registers')
    assert not any(0xa0000 <= a < 0x100000 for _, a, _ in selected.requests)
    assert not selected.writes


def test_v86_stays_read_only_for_dos_control(selected):
    session = selected.session
    before = session_revision(session.vm).snapshot()
    with pytest.raises(ValueError, match='unpaged real-mode'):
        session.call('memory.write', dict(address=REQUEST['address'], expected_sha256=hashlib.sha256(DATA).hexdigest(),
                                          data_base64=base64.b64encode(b'abcdf').decode()))
    with pytest.raises(ValueError, match='unpaged real-mode'):
        session.call('state.set_register', dict(register='EAX', value=100))
    assert not selected.requests and not selected.writes
    assert before == session_revision(session.vm).snapshot()


@pytest.fixture
def protected(selected):
    native = selected.native
    native.update(cpu_mode='protected', instruction_pointer='0x11abd0', linear_pc='0x11abd0')
    native['registers'].update(cs='0x28', ss='0x298', eflags='0x3002', eip='0x11abd0')
    state = native['address_state']
    state.update(cpu_mode='protected', flags='0x3002', segment_semantics='selector', code_bits=32, stack_bits=32)
    for name, attrs in [('cs', '0xcf9a00'), ('ss', '0xcf9300')]:
        state['segments'][name].update(selector=native['registers'][name], base='0x0',
                                        limit='0xffffffff', attributes=attrs)
    return selected


def test_protected_clock_stop_is_explicit_and_never_a_dos_exec_boundary(protected):
    session = protected.session
    result = session.call('state.get_registers')
    assert result['cpu_mode'] == 'protected' and result['code_bits'] == result['stack_bits'] == 32
    assert result['instruction_pointer'] == '0x0011ABD0'
    from fdisbull.qemu_dos_process import QemuDOSProcessSession
    view = QemuDOSProcessSession.registers(session, view='dos')
    assert view['cs'] == result['segments']['cs'] and view['ip'] == result['instruction_pointer']
    assert view['project_address'] is None and not view['project_mapping']['qualified']
    with pytest.raises(ValueError, match='explicit linear or physical'):
        session.call('memory.read', REQUEST)
    assert not protected.requests
    with pytest.raises(ValueError):
        exec_context(session.guest_profile, protected.native, 0x28, 0x11abd0)
    result = session.call('memory.read', dict(address=dict(space='linear', offset='0x00020ffe'), length=5))
    assert result['observation_address_context']['cpu_mode'] == 'protected'
    assert base64.b64decode(result['data_base64']) == DATA


@pytest.mark.parametrize(('path', 'value'), [
    ('cs.attributes', '0xcf9300'), ('ss.attributes', '0xcf9a00'), ('ss.limit', '0xffff'),
    ('cs.base', '0x10000'), ('cs.selector', '0x2b'), ('ss.selector', '0x0'),
    ('cs.attributes', '0xef9a00'), ('ss.base', None),
])
def test_protected_manager_requires_flat_observed_cpu(protected, path, value):
    name, field = path.split('.')
    protected.native['address_state']['segments'][name][field] = value
    if field == 'selector':
        protected.native['registers'][name] = value
    for method, params in [('state.get_registers', {}),
                           ('memory.read', dict(address=dict(space='linear', offset='0x00020ffe'), length=5))]:
        with pytest.raises(ValueError):
            protected.session.call(method, params)
    assert not protected.requests
