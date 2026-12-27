"""An explicit VM stop is terminal, bounded, and separate from guest exit."""
from copy import copy
import json
import time

import pytest

from fdisbull.dosbox_rpc import DebuggerError
from test_qemu_dos_async_resume import owned


def _params(session):
    return dict(scope='owned-machine', session_id=session.session_id)


def _wait(session, op, **overrides):
    params = dict(session_id=op['session_id'], operation_id=op['operation_id'], timeout_ms=0)
    params.update(overrides)
    return session.call('execution.wait', params)


def test_stop_active_child_confirms_reap_without_fabricating_a_guest_return(owned):
    s = owned.session
    params = _params(s)
    stop = s.call('agent.capabilities')['lifecycle']['session_stop']
    assert stop['scope'] == params['scope'] and stop['requires_session_id'] and stop['stopped_only']
    assert not stop['terminates_guest_program']
    op = s.call('session.stop', params)
    assert s.closed and owned.closed == [True]
    receipt = _wait(s, op)
    assert receipt['operation_id'] == op['operation_id'] and receipt['session_id'] == params['session_id']
    assert receipt['state'] == 'exited' and not receipt['running'] and receipt['machine_state'] == 'closed'
    assert receipt['session_terminal'] and receipt['process_reaped'] and receipt['process_returncode'] == 0
    assert receipt['dos_process_state'] == 'session_closed' and receipt['guest_stop_complete'] is False
    assert receipt['stop_reason'] == dict(kind='session_closed', scope='owned-machine')
    assert s._process['termination'] is None and s._process['machine_closed']
    state, ended, metadata = s.project.db.execute(
        'SELECT state, ended, metadata FROM debug_runs WHERE id=?', (s.run_id,)).fetchone()
    assert state == 'exited' and ended and json.loads(metadata)['process']['state'] == 'session_closed'
    raw, = s.project.db.execute('SELECT evidence FROM debug_events WHERE run=? AND operation=?',
                                (s.run_id, 'dos-session-stop')).fetchone()
    assert json.loads(raw) == receipt
    assert not any(op in ('stop', 'cont') for op, _, _ in owned.peer.commands)
    assert not owned.peer.requests


def test_wait_and_repeat_stop_are_detached_after_completion(owned):
    s = owned.session
    params = _params(s)
    op = s.call('session.stop', params)
    original = _wait(s, op)
    _wait(s, op)['stop_reason'].clear()
    s.call('session.stop', params)['operation_id'] = 'bogus'
    assert s.call('session.stop', params) == op and _wait(s, op) == original
    for bad in ({'session_id': 'other'}, {'operation_id': 'other'}, {'timeout_ms': -1},
                {'timeout_ms': False}, {'timeout_ms': 600001}, {'extra': 'field'}):
        with pytest.raises(ValueError):
            _wait(s, op, **bad)
    with pytest.raises(ValueError):
        s.call('session.stop', dict(params, session_id='other'))
    with pytest.raises(ValueError):
        s.call('execution.continue')
    s.close()
    assert owned.closed == [True]


@pytest.mark.parametrize('invalid', [None, {}, {'scope': 'owned-machine'}, {'session_id': 'other'},
                                     {'session_id': 'other', 'scope': 'owned-machine'}, 42])
def test_stop_needs_confirmed_scope_and_current_session_before_io(owned, invalid):
    s = owned.session
    for request in (invalid, dict(_params(s), scope='guest'), dict(_params(s), force=True)):
        with pytest.raises(ValueError):
            s.call('session.stop', request)
    assert not owned.closed and not owned.peer.commands and not owned.peer.requests


@pytest.mark.parametrize('fault', ['pending', 'running', 'deadline', 'changed-owner', 'epoch',
                                   'transaction', 'shutdown', 'unknown', 'prelaunch'])
def test_refused_stop_leaves_the_original_machine_alone(owned, fault):
    s, p = owned.session, owned.peer
    args = _params(s)
    if fault == 'pending':
        assert s.resume()['state'] == 'running'
    elif fault == 'running':
        p.running = True
        p.runstate = 'running'
    elif fault == 'deadline':
        s._rpc_deadline = time.monotonic() - 1
    elif fault == 'changed-owner':
        p.on_query = lambda: setattr(p, 'socket', object())
    elif fault == 'epoch':
        s._process['capture_epoch'] = 'unrelated'
    elif fault == 'transaction':
        s.project.db.execute('BEGIN')
    elif fault in ('shutdown', 'unknown', 'prelaunch'):
        p.runstate = fault
    try:
        with pytest.raises((ValueError, TimeoutError)):
            s.call('session.stop', args)
    finally:
        if fault == 'transaction':
            s.project.db.rollback()
    assert not owned.closed and not s.closed


def test_prelaunch_is_stopped_only_on_a_verified_restored_machine(owned):
    owned.peer.runstate = 'prelaunch'
    owned.vm._checkpoint_restored_stopped = True
    s = owned.session
    receipt = _wait(s, s.call('session.stop', _params(s)))
    assert receipt['process_reaped'] and not receipt['guest_stop_complete']
    assert not any(op == 'cont' for op, _, _ in owned.peer.commands)


def test_only_this_terminal_machine_can_read_its_acknowledgment(owned):
    s = owned.session
    op = s.call('session.stop', _params(s))
    original = s.vm
    try:
        s.vm = copy(original)
        with pytest.raises(DebuggerError):
            _wait(s, op)
        with pytest.raises(DebuggerError):
            s.call('session.stop', _params(s))
    finally:
        s.vm = original
    assert _wait(s, op)['process_reaped'] and owned.closed == [True]


def test_new_machine_identity_while_recording_close_cannot_inherit_receipt(owned, monkeypatch):
    s = owned.session
    original = s.vm

    def replacement(operation, receipt):
        assert operation == 'dos-session-stop' and receipt['process_reaped']
        s.vm = copy(original)

    monkeypatch.setattr(s, '_event', replacement)
    try:
        with pytest.raises(DebuggerError, match='terminal owner') as issue:
            s.call('session.stop', _params(s))
        assert issue.value.result['process_reaped']
        assert owned.closed == [True] and getattr(s, '_dos_stop_receipt', None) is None
    finally:
        s.vm = original


@pytest.mark.parametrize('fault', ['storage', 'close', 'unclean-process', 'live-process'])
def test_failed_cleanup_or_persistence_never_publishes_a_successful_operation(owned, monkeypatch, fault):
    s = owned.session
    params = _params(s)
    if fault == 'storage':
        def fail(operation, record):
            assert operation == 'dos-session-stop'
            raise OSError('receipt storage unavailable')
        monkeypatch.setattr(s, '_event', fail)
    elif fault == 'close':
        prior = s.vm.close
        def fail():
            prior()
            raise OSError('close failed')
        monkeypatch.setattr(s.vm, 'close', fail)
    else:
        monkeypatch.setattr(s.vm.process, 'poll', lambda: 3 if owned.closed and fault == 'unclean-process' else None)
    with pytest.raises((OSError, DebuggerError)):
        s.call('session.stop', params)
    assert owned.closed == [True] and getattr(s, '_dos_stop_receipt', None) is None
    with pytest.raises((OSError, DebuggerError)):
        s.call('session.stop', params)
    assert owned.closed == [True]
