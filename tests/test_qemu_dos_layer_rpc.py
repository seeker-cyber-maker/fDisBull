"""Real project layer definitions with an in-memory QMP boundary."""
from copy import deepcopy
from types import SimpleNamespace
import struct
import time

import pytest

from fdisbull.dosbox_rpc import DebuggerError
from fdisbull.qemu_dos_process import observe_mcbs
from fdisbull.qemu_layers import LAYER_COMMANDS
from test_qemu_dos_async_resume import owned


@pytest.fixture
def stack(owned, monkeypatch):
    s, p = owned.session, owned.peer
    s.vm.qmp_commands = LAYER_COMMANDS
    s.capabilities['code_layers'] = True
    s._reset_native_layers()
    base = p.cs * 16
    struct.pack_into('<BHH', p.ram, 0x10000, ord('M'), 0x1800, 0xffe)
    struct.pack_into('<BHH', p.ram, base-16, ord('Z'), p.cs, 0x1000)
    p.ram[base:base+2] = b'\xcd\x20'
    struct.pack_into('<H', p.ram, base+0x16, 0x1800)
    p.ram[base+0x100:base+0x105] = bytes.fromhex('90b8254ccd')
    s._process['allocation'] = observe_mcbs(lambda a, n: bytes(p.ram[a:a+n]), 0x1000)[-1]
    address = hex(s.project.regions(1)[0].start + 2)
    owned.ids = [s.project.debug_layer(f'choice {n}', kind='ram', patches=[
        dict(address=address, expected_hex='25', data_hex=n)])['layer'] for n in ('07', '0f')]
    owned.changes, owned.observations = [], []
    owned.after_accept = None
    old = p.call

    def qmp(command, args=None, **kwargs):
        if command == 'x-fdisbull-layer-observe':
            owned.observations.append(len(owned.changes))
            if owned.changes and owned.after_accept:
                owned.after_accept()
            return {'generation': len(owned.changes), 'execution-bytes': 0}
        if command == 'x-fdisbull-layer-configure':
            assert not p.running and args['generation'] == len(owned.changes)
            assert not args['execute']
            for item in args['ram']:
                assert item['address'] == base + 0x102
                assert item['before'] == bytes([p.ram[base+0x102]]).hex()
                p.ram[base+0x102] = int(item['after'], 16)
            owned.changes.append(deepcopy(args))
            return {'generation': len(owned.changes), 'ram-bytes': len(args['ram']), 'execution-bytes': 0}
        return old(command, args, **kwargs)

    monkeypatch.setattr(p, 'call', qmp)
    return owned


def _request(o, active, generation):
    return o.session.call('layers.configure', dict(session_id=o.session.session_id,
                                                   active=active, expected_generation=generation))


def test_local_layer_transition_uses_ordered_project_ids_and_exact_generation(stack):
    s = stack.session
    caps = s.call('agent.capabilities')['layers']
    assert caps['methods'] == ['layers.configure'] and caps['requires_expected_generation']
    assert caps['storage'] == 'project-source' and caps['requires_session_id']
    for g, (active, value) in enumerate([(stack.ids, 15), (stack.ids[::-1], 7), ([], 37)]):
        requested = active[:]
        reply = _request(stack, requested, g)
        requested.clear()
        assert reply['completed'] and reply['session_id'] == s.session_id
        assert reply['active'] == active and reply['generation'] == g + 1
        assert reply['guest_instructions_during_transition'] == 0
        assert reply['native_result']['active'] == active
        assert stack.peer.ram[0x20102] == value
        reply['active'].append('not-a-layer')
        assert s.layers()['active'] == active
        with pytest.raises(ValueError, match='generation'):
            _request(stack, [], g)
        assert len(stack.changes) == g + 1 and stack.peer.ram[0x20102] == value
    assert not stack.closed
    assert not stack.peer.requests
    assert s.project.db.execute("SELECT count(*) FROM debug_events WHERE operation='layer-transition'").fetchone()[0] == 3


@pytest.mark.parametrize('invalid', [
    {'active': None}, {'active': 'abc'}, {'active': [False]}, {'active': ['A'*32]},
    {'active': ['f'*32] * 2}, {'active': [f'{i:032x}' for i in range(65)]},
    {'ram': []}, {'execute': []}, {'active': ('f'*32,)}, {'expected_generation': -1},
    {'expected_generation': True}, {'expected_generation': '0'}, {'expected_generation': 1.0},
    {'expected_generation': 2**64}, {'session_id': None}, {'session_id': 'old'},
    {'conflict': 'keep_changed'}, {'timeout_ms': 1000},
])
def test_wrong_request_is_refused_without_io(stack, invalid):
    s = stack.session
    args = dict(active=[], expected_generation=0, session_id=s.session_id)
    with pytest.raises(ValueError):
        s.call('layers.configure', dict(args, **invalid))
    assert not stack.peer.commands and not stack.changes and not stack.observations and not stack.closed


@pytest.mark.parametrize('field', ['session_id', 'active', 'expected_generation'])
def test_layer_switch_requires_every_guard(stack, field):
    s = stack.session
    args = dict(active=[], expected_generation=0, session_id=s.session_id)
    del args[field]
    with pytest.raises(ValueError):
        s.call('layers.configure', args)
    assert not stack.peer.commands and not stack.changes and not stack.observations


@pytest.mark.parametrize('reason', ['running', 'missing-command', 'wrong-version', 'v86', 'held-task',
                                   'orphaned', 'transaction', 'unknown', 'wrong-psp', 'preimage', 'backing'])
def test_unavailable_or_wrong_layer_never_changes_the_stack(stack, reason):
    s, p = stack.session, stack.peer
    requested = stack.ids
    if reason == 'running':
        p.running = True
    elif reason == 'missing-command':
        s.vm.qmp_commands = {'x-fdisbull-layer-configure'}
    elif reason == 'wrong-version':
        s.version = dict(s.version, id=-1)
    elif reason == 'v86':
        s._process['v86_context'] = dict(mode='v86')
    elif reason == 'held-task':
        s._dos_task_binding = {'task_id': 'one'}
    elif reason == 'orphaned':
        s._process['source_mapping']['live'] = False
    elif reason == 'transaction':
        s.project.db.execute('BEGIN')
    elif reason == 'unknown':
        requested = ['a'*32]
    elif reason == 'wrong-psp':
        p.ram[0x20016] ^= 1
    elif reason == 'preimage':
        p.ram[0x20102] ^= 1
    elif reason == 'backing':
        binding = dict(space='physical', run=s.run_id, epoch=s._runtime_epoch, spans=[[0x20102, 1]])
        requested = [s.project._store_debug_layer('native', s.version['id'], dict(kind='ram',
            native_binding=binding, patches=[dict(address='0x20102', expected_hex='25', data_hex='21')]))['layer']]
    before = p.ram[:]
    try:
        if reason in ('missing-command', 'v86', 'held-task', 'orphaned'):
            assert not s.call('agent.capabilities')['layers']['methods']
        with pytest.raises(ValueError):
            _request(stack, requested, 0)
    finally:
        if reason == 'transaction':
            s.project.db.rollback()
    assert p.ram == before and not stack.changes and not stack.closed
    assert s._layer_active == [] and s._layer_generation == 0


@pytest.mark.parametrize('fault', ['timeout', 'channel', 'active', 'observation'])
def test_lost_receipt_keeps_evidence_and_retires_the_original_owner_once(stack, fault):
    s = stack.session

    def fault_at_readback():
        if fault == 'timeout':
            s._rpc_deadline = time.monotonic() - 1
        elif fault == 'channel':
            stack.peer.socket = object()
        elif fault == 'active':
            s._layer_active = []
        else:
            raise DebuggerError('Injected readback failure')

    stack.after_accept = fault_at_readback
    with pytest.raises((DebuggerError, TimeoutError)) as problem:
        _request(stack, stack.ids, 0)
    assert problem.value.result['active'] == stack.ids
    assert len(stack.changes) == 1 and stack.closed == [True]
    assert s._rpc_deadline is None and s._deadline is None and not s._execution_rpc_busy


@pytest.mark.parametrize('phase', ['before', 'after'])
def test_tracker_failure_retains_an_accepted_transition_only(stack, phase):
    s = stack.session
    primary = RuntimeError('Tracking callback interrupted')

    def fail(where):
        if where == phase:
            raise primary

    s._automatic_runtime_tracker = SimpleNamespace(
        before_execution=lambda _: fail('before'), after_stop=lambda _: fail('after'))
    with pytest.raises(RuntimeError) as raised:
        _request(stack, stack.ids, 0)
    assert raised.value is primary
    if phase == 'after':
        assert len(stack.changes) == 1 and stack.closed == [True]
        assert primary.result['active'] == stack.ids and primary.result['generation'] == 1
    else:
        assert not hasattr(primary, 'result') and not stack.closed and not stack.changes
    assert s._dos_control_reader is None and not s._execution_rpc_busy


def test_new_channel_in_tracking_never_receives_the_transition(stack):
    s = stack.session
    s._automatic_runtime_tracker = SimpleNamespace(
        before_execution=lambda _: setattr(stack.peer, 'socket', object()), after_stop=lambda _: None)
    with pytest.raises(DebuggerError, match='original owner'):
        _request(stack, stack.ids, 0)
    assert not stack.changes and not stack.closed


def test_selection_rechecks_the_definition_consumed_by_native_layers(stack, monkeypatch):
    s = stack.session
    original = s.project.debug_layer_info
    selected = stack.ids[0]
    reads = []

    def alternate(identifier):
        item = original(identifier)
        if identifier == selected:
            reads.append(identifier)
            if len(reads) == 2:
                item['native_binding'] = dict(space='physical', run=s.run_id,
                                              epoch=s._runtime_epoch, spans=[[0x20102, 1]])
        return item

    monkeypatch.setattr(s.project, 'debug_layer_info', alternate)
    with pytest.raises(ValueError, match='selection'):
        _request(stack, [selected], 0)
    assert len(reads) == 2 and not stack.changes and not stack.closed


def test_existing_backing_stack_cannot_be_cleared_by_source_selection(stack):
    s = stack.session
    binding = dict(space='physical', run=s.run_id, epoch=s._runtime_epoch, spans=[[0x20102, 1]])
    layer = s.project._store_debug_layer('raw', s.version['id'], dict(kind='ram',
        native_binding=binding, patches=[dict(address='0x20102', expected_hex='25', data_hex='33')]))['layer']
    s.layers([layer])
    with pytest.raises(ValueError, match='project source'):
        _request(stack, [], 1)
    assert s.layers()['active'] == [layer] and stack.peer.ram[0x20102] == 0x33
    assert len(stack.changes) == 1 and not stack.closed


@pytest.mark.parametrize('change', ['psp', 'moved', 'old-layer-data'])
def test_clearing_requires_the_original_live_dos_allocation_and_old_stack(stack, change):
    s, p = stack.session, stack.peer
    _request(stack, stack.ids, 0)
    assert p.ram[0x20102] == 0x0f
    if change == 'psp':
        p.ram[0x20016] ^= 1
    elif change == 'moved':
        s._process['source_mapping']['live_ranges'][0]['runtime_address'] += 8
    else:
        s._layer_active.reverse()
    with pytest.raises(ValueError):
        _request(stack, [], 1)
    assert p.ram[0x20102] == 0x0f and s._layer_generation == 1 and len(stack.changes) == 1


def test_accepted_transition_retained_even_if_event_persistence_fails(stack, monkeypatch):
    s = stack.session
    original = s._event
    primary = OSError('Failed layer-event write')

    def event(operation, evidence):
        if operation == 'layer-transition':
            raise primary
        return original(operation, evidence)

    monkeypatch.setattr(s, '_event', event)
    with pytest.raises(OSError) as raised:
        _request(stack, stack.ids, 0)
    assert raised.value is primary and primary.result['active'] == stack.ids
    assert len(stack.changes) == 1 and stack.closed == [True]


def test_clear_rechecks_old_allocation_after_tracking_callback(stack):
    s, p = stack.session, stack.peer
    _request(stack, stack.ids, 0)

    def change_psp(reason):
        p.ram[0x20016] ^= 1

    s._automatic_runtime_tracker = SimpleNamespace(before_execution=change_psp, after_stop=lambda _: None)
    with pytest.raises(ValueError, match='PSP'):
        _request(stack, [], 1)
    assert p.ram[0x20102] == 0x0f and len(stack.changes) == 1 and not stack.closed


@pytest.mark.parametrize('change', ['psp', 'address'])
def test_activation_rechecks_requested_allocation_after_tracking_callback(stack, change):
    s, p = stack.session, stack.peer

    def move(reason):
        if change == 'psp':
            p.ram[0x20016] ^= 1
        else:
            s._process['source_mapping']['live_ranges'][0]['runtime_address'] += 8

    s._automatic_runtime_tracker = SimpleNamespace(before_execution=move, after_stop=lambda _: None)
    with pytest.raises(ValueError):
        _request(stack, stack.ids, 0)
    assert p.ram[0x20102] == 0x25 and not stack.changes and not stack.closed
