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


LINEAR = dict(space='linear', offset='0x00020109')


def watch(dos, access='w'):
    return breakpoint_rpc(dos, CREATE, dict(kind=access, address=deepcopy(LINEAR)))


@pytest.mark.parametrize('access,kind', [('w', 2), ('r', 3), ('rw', 4)])
def test_data_projection_owns_only_one_byte_and_preserves_other_controls(dos, access, kind):
    original = dos.breakpoint(BASE + 0x109)
    initial = deepcopy(dos.breakpoints)
    created = watch(dos, access)
    identifier = created['breakpoint_id']
    assert created['kind'] == access and created['address'] == LINEAR and created['once'] is False
    assert created['alias'] == dict(address=BASE + 0x109, kind=kind, access=access,
                                    length=1, owner='user', rpc_address=LINEAR)
    assert created['native_result']['breakpoint_id'] == identifier
    created['address'].clear()
    created['alias']['rpc_address'].clear()
    assert rpc_address(dos, identifier, dos.breakpoints[identifier]) == LINEAR
    for other in ('w', 'r', 'rw'):
        with pytest.raises(ValueError):
            watch(dos, other)
    with pytest.raises(ValueError):
        delete(dos, original['breakpoint_id'])
    removed = delete(dos, identifier)
    assert removed['deleted'] and removed['alias']['rpc_address'] == LINEAR
    assert dos.breakpoints == initial and removed['state_revision'] > created['state_revision']
    assert dos.remote.requests == ['Z1,20109,1', f'Z{kind},20109,1', f'z{kind},20109,1']


@pytest.mark.parametrize('change', [
    dict(kind='x'), dict(kind='watchpoint'), dict(kind=[]), dict(once=0), dict(once=True), dict(length=2),
    dict(length=1), dict(address=ADDRESS), dict(address=dict(LINEAR, segment='0x2000')),
    dict(address=dict(LINEAR, space='physical')),
    *[dict(address=dict(LINEAR, offset=n)) for n in
      ('0x20109', '0x000004FF', '0x000A0000', '0x100020109', '0x0002010g', True)],
])
def test_bad_watch_schema_refuses_before_io(dos, change):
    with pytest.raises(ValueError):
        breakpoint_rpc(dos, CREATE, dict(dict(kind='r', address=LINEAR), **change))
    assert not dos.remote.requests and not dos.vm.qmp.calls


@pytest.mark.parametrize('collision', ['user', 'automatic-runtime-tracking'])
def test_overlapping_native_data_control_cannot_be_shared(dos, collision):
    dos._create_machine_breakpoint(BASE + 0x108, access='rw', length=2, owner=collision)
    before = deepcopy(dos.breakpoints)
    with pytest.raises(ValueError):
        watch(dos, 'r')
    assert dos.breakpoints == before and dos.remote.requests == ['Z4,20108,2']


@pytest.mark.parametrize('access,offset,length', [('rw', 0x109, 1), ('r', 0x108, 2), ('w', 0x108, 4)])
def test_direct_control_cannot_shadow_a_live_rpc_byte(dos, access, offset, length):
    point = watch(dos)['breakpoint_id']
    before = deepcopy(dos.breakpoints)
    with pytest.raises(ValueError):
        dos.breakpoint(BASE + offset, access=access, length=length)
    assert dos.breakpoints == before and dos.remote.requests == ['Z2,20109,1']
    assert delete(dos, point)['deleted']
    direct = dos.breakpoint(BASE + offset, access=access, length=length)
    assert dos.delete_breakpoint(direct['breakpoint_id'])['deleted']


@pytest.mark.parametrize('install', [create, watch])
@pytest.mark.parametrize('field', ['live', 'range', 'allocation', 'identity', 'task', 'scheduler', 'revision'])
def test_source_changes_during_final_query_refuse_before_remote_insertion(dos, install, field):
    def change():
        process = dos._process
        if field == 'live':
            process['source_mapping']['live'] = False
        elif field == 'range':
            process['source_mapping']['live_ranges'][0]['length'] = 2
        elif field == 'allocation':
            process['allocation']['end'] -= 16
        elif field == 'identity':
            process['parent_psp_segment'] += 1
        elif field == 'task':
            dos._dos_task_monitor = {'active': True}
        elif field == 'scheduler':
            dos._dos_scheduler = {'enabled': True}
        else:
            dos.vm.session_revision.effect()

    def guard(name):
        if name == 'breakpoint':
            dos.vm.qmp.on_call = lambda command: change()

    dos.vm.operation_guard = guard
    with pytest.raises(ValueError):
        install(dos)
    assert not dos.remote.requests and not dos.breakpoints and not dos.vm.closed


@pytest.mark.parametrize('install', [create, watch])
def test_conflicting_machine_state_cannot_authorize_insertion(dos, install):
    def guard(name):
        if name == 'breakpoint':
            dos.vm.qmp.call = lambda command: dict(running=False, status='running')

    dos.vm.operation_guard = guard
    with pytest.raises(ValueError):
        install(dos)
    assert not dos.remote.requests and not dos.vm.closed


@pytest.mark.parametrize('scope', ['v86', 'unbound', 'task', 'scheduler'])
def test_image_control_discovery_matches_launch_scope(dos, scope):
    from fdisbull.qemu_breakpoint_rpc import image_available
    assert image_available(dos)
    if scope == 'v86':
        dos._process['v86_context'] = {'mode': 'v86'}
    elif scope == 'unbound':
        dos._process['source_mapping']['live'] = False
    elif scope == 'task':
        dos._dos_task_binding = {'selected': 'other'}
    else:
        dos._dos_scheduler = {'enabled': True}
    assert not image_available(dos)
    with pytest.raises(ValueError):
        watch(dos)
    assert not dos.remote.requests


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
@pytest.mark.parametrize('install', [create, watch])
def test_refusal_never_arms(dos, failure, install):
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
        install(dos)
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


@pytest.mark.parametrize('install', [create, watch])
def test_checkpoint_rebind_is_a_fresh_direct_alias_without_rpc_authority(dos, install):
    from fdisbull.qemu_checkpoint_controls import capture_controls, restore_controls
    from fdisbull.qemu_experiments import _control_view

    dos.capabilities = {}
    dos.metadata['source_sha256'] = dos.version['sha256'] = 'a' * 64
    point = install(dos)
    identifier = point['breakpoint_id']
    assert rpc_address(dos, identifier, dos.breakpoints[identifier]) == point['address']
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
