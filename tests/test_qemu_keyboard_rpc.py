"""Keyboard requests through the stopped local DOS facade."""
from copy import deepcopy
import time

import pytest

from fdisbull.dosbox_rpc import DebuggerError
from fdisbull.qemu_keyboard_rpc import FRAME_EDGES, METHODS
from test_qemu_dos_async_resume import owned


LEASE = '34' * 16


@pytest.fixture
def keys(owned):
    owned.vm.qmp_commands = frozenset({'input-send-event'})
    owned.session.capabilities.update(physical_input=True, dos_process_exit='verified parent callback')
    return owned


def test_selected_capabilities_are_detached_and_profile_specific(keys):
    s = keys.session
    result = s.call('agent.capabilities')
    assert result['backend'] == 'qemu-dos'
    assert result['session_id'] == s.session_id and result['lifecycle']['dos_guest_exit']
    assert result['input']['keyboard_rpc'] == list(METHODS[:3])
    result['native_capabilities']['physical_input'] = False
    assert s.capabilities['physical_input']
    with pytest.raises(ValueError, match='profile'):
        s.call('input.keyboard.press', {'key': 'a'})
    assert not keys.peer.commands
    s.capabilities.update(virtual_keyboard_press=True, virtual_keyboard_type=True)
    assert s.call('agent.capabilities')['input']['keyboard_rpc'] == list(METHODS[:-1])
    s.capabilities.update(frame_key_ownership=True)
    assert s.call('agent.capabilities')['input']['keyboard_rpc'] == list(METHODS)
    s.capabilities.update(physical_input=False, frame_key_ownership=False)
    assert s.call('agent.capabilities')['input']['keyboard_rpc'] == ['input.keyboard.state']


def test_alias_release_and_state_use_the_same_pending_ledger(keys):
    s = keys.session
    initial = s.call('input.keyboard.state')
    assert initial['keyboard']['pending_events'] == initial['keyboard']['owned_keys'] == 0
    down = s.call('input.keyboard.down', dict(key='shift', lease=LEASE, session_id=s.session_id))
    assert down['accepted'] and down['delivery'] == 'queued' and down['guest_consumed'] is None
    assert down['lease'] == LEASE and down['native_result']['lease'] != LEASE
    assert down['state_revision'] > initial['state_revision']
    assert down['keyboard'] == dict(pending_events=1, owned_keys=0, queued_guest_ms=None)
    down['native_result']['lease'] = 'different'
    with pytest.raises(ValueError, match='already owned'):
        s.call('input.keyboard.down', dict(key='a', lease=LEASE))
    current = s.call('input.keyboard.state')
    assert current['state_revision'] == down['state_revision']
    assert current['keyboard'] == down['keyboard']
    current['native_result']['leases'].clear()
    assert len(s.input_state()['leases']) == 1
    state = s._input_storage()
    s._input_mark_dispatched(state, state['pending'][:], 'qmp_dispatched')
    assert s.call('input.keyboard.state')['keyboard'] == dict(pending_events=0, owned_keys=1, queued_guest_ms=0)
    up = s.call('input.keyboard.up', dict(lease=LEASE))
    assert up['accepted'] and up['key'] == 'shift' and up['keyboard']['owned_keys'] == 1
    with pytest.raises(ValueError):
        s.call('input.keyboard.up', dict(lease=LEASE))
    assert len(state['pending']) == 1
    s._input_mark_dispatched(state, state['pending'][:], 'qmp_dispatched')
    assert s.call('input.keyboard.state')['keyboard'] == initial['keyboard']
    with pytest.raises(ValueError):
        s.call('input.keyboard.up', dict(lease=LEASE))


@pytest.mark.parametrize('change', ['outside', 'cancel', 'epoch', 'closed', 'running', 'foreign'])
def test_unrelated_lifetimes_cannot_release_a_hold(keys, change):
    s = keys.session
    if change == 'outside':
        token = s.keyboard_key_down('shift')['lease']
        alias = token.split(':')[-1]
    else:
        token = s.call('input.keyboard.down', dict(key='shift', lease=LEASE))['native_result']['lease']
        alias = LEASE
    request = {'lease': alias}
    if change == 'cancel':
        s.input_cancel_pending()
        s.keyboard_key_down('shift')
    elif change == 'epoch':
        s._runtime_epoch = s._process['capture_epoch'] = 'fresh'
    elif change == 'closed':
        s._input_invalidate('test owner closed')
    elif change == 'running':
        keys.peer.running = True
    elif change == 'foreign':
        request['session_id'] = 'another'
    before = deepcopy(s._input_storage())
    with pytest.raises(ValueError):
        s.call('input.keyboard.up', request)
    assert s._input_storage() == before
    if token in before['leases']:
        assert before['leases'][token]['release'] is None


@pytest.mark.parametrize(('method', 'params'), [
    ('agent.capabilities', {'backend': 'dosbox'}),
    ('input.keyboard.state', {'key': 'q'}),
    ('input.keyboard.down', {'key': 'a'}),
    ('input.keyboard.up', {'lease': LEASE, 'key': 'a'}),
    ('input.keyboard.down', {'lease': LEASE, 'key': 'bad'}),
    ('input.keyboard.down', {'lease': 'A' * 32, 'key': 'a'}),
    ('input.keyboard.down', {'lease': '0' * 31, 'key': 'a'}),
    ('input.keyboard.press', {'key': 'a', 'hold_ms': True}),
    ('input.keyboard.press', {'key': 'a', 'modifiers': ['ctrl']}),
    ('input.keyboard.press', {'key': 'a', 'modifiers': 'shift,shift'}),
    ('input.keyboard.press', {'key': 'q', 'gap_ms': 1001}),
    ('input.keyboard.type', {'text': 'a', 'modifiers': 'shift'}),
    ('input.keyboard.type', {'text': 'wrong☃'}),
    ('input.keyboard.type', {'text': 'a', 'gap_ms': 0}),
    ('input.keyboard.type', {'text': 'a', 'key': 'c'}),
    (FRAME_EDGES, {}),
    (FRAME_EDGES, {'edges': None}),
    (FRAME_EDGES, {'edges': [], 'key': 'a'}),
    (FRAME_EDGES, {'edges': [{'key': 'a', 'pressed': 1}]}),
    (FRAME_EDGES, {'edges': [{'key': 'a', 'pressed': True, 'delay': 1}]}),
    (FRAME_EDGES, {'edges': [{'key': 'esc', 'pressed': True}, {'key': 'escape', 'pressed': False}]}),
    (FRAME_EDGES, {'edges': [{'key': 'foo', 'pressed': True}]}),
    (FRAME_EDGES, {'edges': [{'key': 'a', 'pressed': True}] * 33}),
])
def test_bad_request_is_refused_before_native_io(keys, method, params):
    s = keys.session
    s.capabilities.update(virtual_keyboard_press=True, virtual_keyboard_type=True, frame_key_ownership=True)
    with pytest.raises(ValueError):
        s.call(method, params)
    assert not keys.peer.commands
    assert not getattr(keys.vm, '_physical_input', None)


def test_stale_session_expired_deadline_and_changed_owner_never_arm(keys):
    s = keys.session
    request = dict(key='a', lease=LEASE)
    with pytest.raises(ValueError, match='session'):
        s.call('input.keyboard.down', dict(request, session_id='foreign'))
    s._rpc_deadline = time.monotonic() - 1
    with pytest.raises(TimeoutError):
        s.call('input.keyboard.down', request)
    s._rpc_deadline = None
    assert not keys.peer.commands
    keys.peer.on_query = lambda: setattr(keys.peer, 'socket', object())
    with pytest.raises(DebuggerError, match='owner'):
        s.call('input.keyboard.down', request)
    assert not getattr(keys.vm, '_physical_input', None)


def test_lost_owner_after_make_closes_the_original_once(keys, monkeypatch):
    s = keys.session
    real = s.keyboard_key_down
    actions = []

    def down(key):
        actions.append(key)
        result = real(key)
        keys.peer.socket = object()
        return result

    monkeypatch.setattr(s, 'keyboard_key_down', down)
    with pytest.raises(DebuggerError, match='owner'):
        s.call('input.keyboard.down', dict(key='a', lease=LEASE))
    assert keys.closed == [True] and actions == ['a']
    assert not keys.vm._physical_input['valid']


def test_frame_request_preserves_distinct_paused_ownership_and_result(keys, monkeypatch):
    s = keys.session
    params = dict(edges=[dict(key='esc', pressed=True)])
    with pytest.raises(ValueError, match='profile'):
        s.call(FRAME_EDGES, params)
    assert not keys.peer.commands
    s.capabilities['frame_key_ownership'] = True
    actions = []

    def apply(edges):
        actions.append(deepcopy(edges))
        return dict(native={'edge-capacity': 7}, held=['escape'], guest_consumed=None)

    monkeypatch.setattr(s, 'frame_inputs', apply)
    result = s.call(FRAME_EDGES, params)
    assert actions == [[dict(key='escape', pressed=True)]]
    assert params['edges'][0]['key'] == 'esc'
    assert result['accepted'] and result['delivery'] == 'hardware_edges_at_paused_boundary'
    assert result['keyboard'] == dict(frame_keys=['escape'], frame_edge_capacity=7,
                                      pending_events=0, owned_keys=0, queued_guest_ms=0)
    assert result['guest_consumed'] is None and not s._input_storage()['leases']
    result['keyboard']['frame_keys'].clear()
    assert result['native_result']['held'] == ['escape']


@pytest.mark.parametrize('fault', ['foreign', 'running', 'pending', 'expired', 'changed-owner', 'lost-ack'])
def test_frame_edges_never_dispatch_an_uncertain_batch_twice(keys, monkeypatch, fault):
    s = keys.session
    s.capabilities['frame_key_ownership'] = True
    actions = []

    def apply(edges):
        actions.append(edges)
        if fault == 'lost-ack':
            s._rpc_deadline = time.monotonic() - 1
        if fault == 'changed-owner':
            keys.peer.socket = object()
        return dict(native={'edge-capacity': 7}, held=['a'])

    monkeypatch.setattr(s, 'frame_inputs', apply)
    params = dict(edges=[dict(key='a', pressed=True)])
    if fault == 'foreign':
        params['session_id'] = 'another'
    elif fault == 'running':
        keys.peer.running = True
    elif fault == 'pending':
        assert s.resume()['state'] == 'running'
        assert s._dos_async_pending['vm'] is keys.vm
    elif fault == 'expired':
        s._rpc_deadline = time.monotonic() - 1
    with pytest.raises((ValueError, TimeoutError)):
        s.call(FRAME_EDGES, params)
    sent = fault in ('changed-owner', 'lost-ack')
    assert len(actions) == int(sent)
    assert keys.closed == ([True] if sent else [])
    if sent:
        assert not keys.vm._physical_input['valid']
