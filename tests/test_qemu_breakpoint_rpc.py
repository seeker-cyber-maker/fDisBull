"""Stopped protocol peer with real DOS allocation and machine alias checks."""
from copy import deepcopy
import struct

import pytest

from fdisbull.dosbox_rpc import DebuggerError
from fdisbull.qemu_breakpoint_rpc import breakpoint_rpc, rpc_address
from fdisbull.qemu_dos_process import observe_mcbs
from test_qemu_step_over import BASE, CALLEE, machine


CREATE = 'breakpoints.create'
DELETE = 'breakpoints.delete'
ADDRESS = dict(space='segmented', segment='0x1fff', offset='0x00000118')


@pytest.fixture
def dos(machine):
    m = machine
    m._channel = object()
    m._return_breakpoint = 'reserved'
    m._ready = {'first_mcb_segment': 0x1fff}
    m._read = lambda address, size: bytes(m.ram[address:address+size])
    m.ram[BASE-16:BASE-11] = struct.pack('<BHH', ord('Z'), 0x2000, 0x1000)
    m.ram[BASE:BASE+2] = b'\xcd\x20'
    m.ram[BASE+0x16:BASE+0x18] = b'\x10\x00'
    m._process = dict(state='active', capture_epoch=m._runtime_epoch, psp_segment=0x2000,
                      parent_psp_segment=0x10, allocation=observe_mcbs(m._read, 0x1fff)[0],
                      source_mapping=dict(live=True, live_ranges=[dict(runtime_address=BASE+0x100, length=10)]))
    return m


def create(dos):
    return breakpoint_rpc(dos, CREATE, dict(kind='execution', address=deepcopy(ADDRESS), once=False))


def delete(dos, identifier):
    return breakpoint_rpc(dos, DELETE, dict(breakpoint_id=identifier))


def test_segment_projection_round_trip_preserves_registry_and_original_address(dos):
    original = dos.breakpoint(BASE + 0x100)
    saved, next_id = deepcopy(dos.breakpoints), dos.next_bp
    result = create(dos)
    identifier = result['breakpoint_id']
    assert result['address'] == dict(ADDRESS, segment='0x1FFF')
    assert result['kind'] == 'execution' and result['once'] is False
    assert result['session_id'] == dos.session_id
    assert result['native_result']['breakpoint_id'] == identifier
    assert result['native_result']['address'] == hex(CALLEE)
    assert result['alias'] == dict(dos.breakpoints[identifier], rpc_address=result['address'])
    result['alias']['rpc_address'].clear()
    result['address'].clear()
    with pytest.raises(ValueError):
        create(dos)
    with pytest.raises(ValueError):
        delete(dos, original['breakpoint_id'])
    deleted = delete(dos, identifier)
    assert deleted['alias']['rpc_address'] == dict(ADDRESS, segment='0x1FFF')
    assert deleted['state_revision'] > result['state_revision']
    assert deleted['deleted'] and deleted['breakpoint_id'] == identifier
    assert dos.breakpoints == saved and dos.next_bp == next_id
    assert dos.remote.requests == ['Z1,20100,1', 'Z1,20108,1', 'z1,20108,1']
    with pytest.raises(ValueError):
        delete(dos, identifier)
    assert create(dos)['breakpoint_id'] != identifier


@pytest.mark.parametrize('params', [
    None, [], {}, dict(kind='execution', address=ADDRESS, once=0),
    dict(kind='execution', address=ADDRESS, once=True), dict(kind='w', address=ADDRESS),
    dict(kind='execution', address=ADDRESS, length=1),
    *[dict(kind='execution', address=address) for address in [
        dict(space='linear', offset='0x00020108'), dict(ADDRESS, space='physical'),
        dict(ADDRESS, segment='0x1ff'), dict(ADDRESS, offset='0x118'), dict(ADDRESS, offset=True),
        dict(ADDRESS, offset='0x00010000'), dict(ADDRESS, offset='0x00000g01'),
        dict(ADDRESS, segment='0xffff'), dict(ADDRESS, extra=True)]],
])
def test_reject_wrong_schema_and_wrapping_before_native_reads(dos, params):
    with pytest.raises(ValueError):
        breakpoint_rpc(dos, CREATE, params)
    assert dos.vm.qmp.calls == dos.remote.requests == []


@pytest.mark.parametrize('failure', ['protected', 'width', 'hidden', 'dead-psp', 'freed', 'outside',
                                     'running', 'pending', 'task', 'expired', 'guard', 'swap'])
def test_refusal_never_arms(dos, failure):
    if failure == 'protected':
        dos.state['cpu_mode'] = 'protected'
    elif failure == 'width':
        dos.state['code_bits'] = 32
    elif failure == 'hidden':
        dos.state['segments']['cs']['base'] = hex(BASE - 16)
    elif failure == 'dead-psp':
        dos.ram[BASE] = 0
    elif failure == 'freed':
        dos.ram[BASE-14] = 0
    elif failure == 'outside':
        dos._process['source_mapping']['live_ranges'][0]['length'] = 8
    elif failure == 'running':
        dos.vm.qmp.call = lambda command: {'running': True}
    elif failure == 'pending':
        dos._dos_async_pending = {}
    elif failure == 'task':
        dos._dos_task_binding = {'task_id': 'other'}
    elif failure == 'expired':
        dos._rpc_deadline = -1
    elif failure == 'guard':
        def guard(name):
            if name == 'breakpoint':
                raise ValueError('history fence')
        dos.vm.operation_guard = guard
    elif failure == 'swap':
        dos.vm.qmp.on_call = lambda command: setattr(dos, 'breakpoints', {})
    with pytest.raises((ValueError, TimeoutError)):
        create(dos)
    assert not dos.remote.requests and not dos.breakpoints and not dos.vm.closed


@pytest.mark.parametrize('change', ['hook', 'parent', 'watch', 'alias', 'epoch', 'session', 'owner'])
def test_delete_never_removes_ambiguous_or_private_controls(dos, change):
    identifier = create(dos)['breakpoint_id']
    record = dos.breakpoints[identifier]
    if change == 'hook':
        dos._qemu_hooks = {'h': dict(breakpoint_id=identifier)}
    elif change == 'parent':
        dos._return_breakpoint = identifier
    elif change == 'watch':
        record.update(kind=2, access='w')
    elif change == 'alias':
        dos.breakpoints['tracker'] = dict(record, owner='automatic-runtime-tracking')
    elif change == 'epoch':
        dos._process['capture_epoch'] = dos._runtime_epoch = 'other'
    elif change == 'session':
        dos.vm.session_revision.session_id = 'foreign'
    elif change == 'owner':
        record['owner'] = 'automatic-runtime-tracking'
    before = deepcopy(dos.breakpoints)
    with pytest.raises(ValueError):
        delete(dos, identifier)
    assert dos.breakpoints == before and dos.remote.requests == ['Z1,20108,1']


@pytest.mark.parametrize('creating', [True, False])
@pytest.mark.parametrize('failure', ['reject', 'lost', 'swap', 'deadline'])
def test_uncertain_dispatch_retires_original_without_replay(dos, creating, failure):
    if not creating:
        identifier = create(dos)['breakpoint_id']
    original = dos.vm
    replacement = object()
    if failure == 'reject':
        dos.remote.reject = 'Z' if creating else 'z'
    elif failure == 'lost':
        def lost(command):
            raise TimeoutError('lost reply')
        dos.remote.on_request = lost
    elif failure == 'swap':
        dos.remote.on_request = lambda command: setattr(dos, 'vm', replacement)
    else:
        dos._rpc_deadline = 1
        dos.remote.on_request = lambda command: setattr(dos.clock, 'now', 2)
    with pytest.raises((DebuggerError, TimeoutError)):
        create(dos) if creating else delete(dos, identifier)
    assert original.closed and original._fdisbull_control_quarantine
    assert dos.remote.requests == (['Z1,20108,1'] if creating else ['Z1,20108,1', 'z1,20108,1'])
    if failure == 'swap':
        assert dos.vm is replacement


def test_parent_control_changed_during_final_status_check_refuses_delete(dos):
    identifier = create(dos)['breakpoint_id']
    dos.vm.qmp.on_call = lambda command: setattr(dos, '_return_breakpoint', identifier)
    with pytest.raises(ValueError, match='private'):
        delete(dos, identifier)
    assert identifier in dos.breakpoints and dos.remote.requests == ['Z1,20108,1']


def test_checkpoint_rebind_is_a_fresh_direct_alias_without_rpc_authority(dos):
    from fdisbull.qemu_checkpoint_controls import capture_controls, restore_controls
    from fdisbull.qemu_experiments import _control_view

    dos.capabilities = {}
    dos.metadata['source_sha256'] = dos.version['sha256'] = 'a' * 64
    identifier = create(dos)['breakpoint_id']
    assert rpc_address(dos, identifier, dos.breakpoints[identifier]) == dict(ADDRESS, segment='0x1FFF')
    saved = capture_controls(dos)
    assert set(saved['breakpoints'][0]) == {'id', 'address', 'kind', 'access', 'length', 'owner'}
    dos.breakpoints = {}
    dos._process['capture_epoch'] = dos._runtime_epoch = 'new-epoch'
    fresh = restore_controls(dos, saved, saved['epoch'])['breakpoints'][identifier]
    assert _control_view(saved) == _control_view(capture_controls(dos))
    assert rpc_address(dos, fresh, dos.breakpoints[fresh]) is None
    for key in (identifier, fresh):
        with pytest.raises(ValueError):
            delete(dos, key)
    assert dos.delete_breakpoint(fresh)['deleted']
    assert not dos.breakpoints


def test_equal_record_replacement_cannot_inherit_rpc_authority(dos):
    identifier = create(dos)['breakpoint_id']

    def replace(command):
        dos.breakpoints[identifier] = deepcopy(dos.breakpoints[identifier])

    dos.vm.qmp.on_call = replace
    with pytest.raises(DebuggerError, match='alias identity'):
        delete(dos, identifier)
    assert rpc_address(dos, identifier, dos.breakpoints[identifier]) is None
    assert dos.remote.requests == ['Z1,20108,1']
