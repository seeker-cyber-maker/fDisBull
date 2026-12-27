"""Control a DOS process through operation IDs against the authored QMP peer."""
import time

import pytest

from fdisbull.dosbox_rpc import DebuggerError
from test_qemu_dos_async_resume import owned, dispatches
from test_qemu_pending_event_dos import pending_dos, event


def wait(s, command, timeout=0):
    return s.call('execution.wait', dict(operation_id=command['operation_id'], timeout_ms=timeout))


def test_poll_pause_and_replay_without_new_execution(owned):
    s, p = owned.session, owned.peer
    a = s.call('execution.continue', {'session_id': s.session_id})
    assert a['state'] == 'running' and a['session_id'] == s.session_id
    assert wait(s, a)['running'] is True and wait(s, a, 5)['running'] is True
    with pytest.raises(ValueError):
        s.call('execution.continue')
    b = s.call('execution.pause')
    assert a['operation_id'] != b['operation_id']
    assert 'state' not in b
    count = len(p.commands)
    result = wait(s, a)
    assert result['stop_reason'] == {'kind':'pause'} and result['state'] == 'stopped'
    assert 'running' not in result
    assert result == wait(s, b)
    result['stop_reason']['kind'] = 'edited'
    assert wait(s, b)['stop_reason']['kind'] == 'pause'
    assert len(p.commands) == count
    with pytest.raises(ValueError):
        s.call('execution.pause')
    assert dispatches(p) == ['cont', 'stop']
    c = s.call('execution.continue')
    for stale in (a, b):
        with pytest.raises(ValueError):
            wait(s, stale)
    assert wait(s, c)['running']
    assert dispatches(p) == ['cont', 'stop', 'cont']


@pytest.mark.parametrize('arrival', ['immediate', 'wait', 'pause', 'external-status'])
def test_verified_return_wins_and_is_retained_once(owned, arrival):
    s, p = owned.session, owned.peer
    if arrival == 'immediate':
        p.on_continue = owned.finish
    a = s.call('execution.continue')
    if arrival != 'immediate':
        owned.finish()
    if arrival == 'external-status':
        assert s.status()['process']['state'] == 'exited'
    if arrival == 'pause':
        b = s.call('execution.pause')
        assert wait(s, b) == wait(s, a)
    done = wait(s, a, 200)
    assert done['state'] == 'exited'
    assert done['stop_reason']['kind'] == 'guest_exit'
    exit_record = done['stop_reason']['guest_exit']
    assert int(exit_record['psp'], 16) == 0x2000
    assert int(exit_record['parent_psp'], 16) == 0x1800
    assert exit_record['code'] == 37 and not exit_record['resident']
    assert 'requested_exit_code' not in exit_record
    assert done == wait(s, a)
    assert dispatches(p) == ['cont']
    assert len(list(s.project.db.execute("SELECT 1 FROM debug_events WHERE operation='dos-process-return'"))) == 1
    with pytest.raises(ValueError):
        s.call('execution.continue')
    assert dispatches(p) == ['cont']


@pytest.mark.parametrize('params', [None, True, {}, {'timeout_ms': 0}, {'operation_id': 'op-1'},
    {'operation_id':'foreign','timeout_ms':0}])
def test_wait_refuses_unknown_parameters_without_io(owned, params):
    with pytest.raises(ValueError):
        owned.session.call('execution.wait', params)
    assert not owned.peer.commands


@pytest.mark.parametrize('bad', [False, 1.5, '0', -1, 600001, None])
def test_live_wait_rejects_invalid_deadlines_before_io(owned, bad):
    s, p = owned.session, owned.peer
    a = s.call('execution.continue')
    calls = len(p.commands)
    with pytest.raises(ValueError):
        wait(s, a, bad)
    assert len(p.commands) == calls
    assert wait(s, a)['running']


def test_inherited_deadline_and_wrong_owner_refuse_before_dispatch(owned):
    s, p = owned.session, owned.peer
    for params in ({'session_id':'foreign'}, {'fast_forward':True}, [], {'operation_id':0}):
        with pytest.raises(ValueError):
            s.call('execution.continue', params)
    with pytest.raises(ValueError):
        s.call('execution.pause')
    s._rpc_deadline = time.monotonic()-1
    with pytest.raises(TimeoutError):
        s.call('execution.continue')
    assert not p.commands


def test_uncertain_continue_never_retries(owned):
    def lose():
        raise TimeoutError('uncertain dispatch')
    owned.peer.on_continue = lose
    with pytest.raises(TimeoutError):
        owned.session.call('execution.continue')
    assert dispatches(owned.peer) == ['cont'] and len(owned.closed) == 1


def test_keep_control_guards_and_avoid_adopting_direct_resume(owned):
    s, p = owned.session, owned.peer
    point = s.breakpoint(0x20100)['breakpoint_id']
    with pytest.raises(ValueError, match='breakpoints'):
        s.call('execution.continue')
    assert not dispatches(p)
    s.delete_breakpoint(point)
    s.resume()
    for method in ('execution.continue', 'execution.pause'):
        with pytest.raises(ValueError):
            s.call(method)
    assert dispatches(p) == ['cont']
    s.pause()
    assert dispatches(p) == ['cont', 'stop']


@pytest.mark.parametrize('finish', ['paused', 'debug', 'exit'])
def test_late_pause_reserves_one_stop_until_actual_observation(owned, monkeypatch, finish):
    s, p = owned.session, owned.peer
    start = s.call('execution.continue')
    original = p.call

    def delayed(command, *args, **kwargs):
        if command == 'stop':
            p.commands.append((command, None, p.operation_deadline))
            with pytest.raises(ValueError, match='reentrant'):
                s.call('execution.pause')
            return {}
        return original(command, *args, **kwargs)

    monkeypatch.setattr(p, 'call', delayed)
    pause = s.call('execution.pause')
    assert wait(s, pause)['running'] is True
    assert not s.vm.machine_stopped
    with pytest.raises(ValueError):
        s.call('execution.pause')
    assert s.pause()['state'] == 'running'
    if finish == 'exit':
        owned.finish()
    else:
        p.running, p.runstate = False, finish
    result = wait(s, pause)
    assert result['stop_reason']['kind'] == {'paused':'pause','debug':'stopped','exit':'guest_exit'}[finish]
    assert result == wait(s, start)
    assert dispatches(p) == ['cont', 'stop']


def test_direct_pause_can_resolve_a_pending_rpc(owned):
    s = owned.session
    start = s.call('execution.continue')
    assert s.pause()['state'] == 'stopped'
    assert wait(s, start)['stop_reason']['kind'] == 'pause'
    s._runtime_epoch = 'other'
    with pytest.raises(ValueError, match='lifetime'):
        wait(s, start)
    assert not owned.closed


def test_wait_does_not_renew_outer_deadline_between_polls(owned, monkeypatch):
    from fdisbull import qemu_execution_rpc
    from types import SimpleNamespace
    s, p = owned.session, owned.peer
    start = s.call('execution.continue')
    s._rpc_deadline = bound = time.monotonic() + 1
    clock = SimpleNamespace(monotonic=time.monotonic)

    def expire(delay):
        assert 0 < delay <= .01
        s._rpc_deadline = None
        clock.monotonic = lambda: bound + 1

    clock.sleep = expire
    monkeypatch.setattr(qemu_execution_rpc, 'time', clock)
    calls = len(p.commands)
    with pytest.raises(TimeoutError):
        wait(s, start, 5000)
    assert len(p.commands) == calls + 1
    assert p.operation_deadline is None and s.vm.operation_deadline is None
    assert not owned.closed
    assert s.call('execution.pause')['operation_id']


@pytest.mark.parametrize('where', ['continue', 'wait', 'pause', 'direct-status', 'mid-query'])
def test_lost_socket_invalidates_the_original_operation(owned, where):
    s, p = owned.session, owned.peer
    def change():
        p.socket = object()
    if where == 'continue':
        p.on_continue = change
    else:
        start = s.call('execution.continue')
        if where == 'mid-query':
            p.on_query = change
        else:
            change()
    calls = len(p.commands)
    with pytest.raises(DebuggerError):
        if where in ('continue', 'pause'):
            s.call('execution.' + where)
        elif where == 'direct-status':
            s.status()
        else:
            wait(s, start)
    if where not in ('continue', 'mid-query'):
        assert len(p.commands) == calls
    assert dispatches(p) == ['cont']
    assert len(owned.closed) == 1 and s._dos_async_pending is None


def test_superseded_waiter_cannot_stop_the_next_operation(owned, monkeypatch):
    from fdisbull import qemu_execution_rpc
    s, p = owned.session, owned.peer
    first = s.call('execution.continue')
    second = []
    def supersede(delay):
        s.call('execution.pause')
        second.append(s.call('execution.continue'))
    monkeypatch.setattr(qemu_execution_rpc.time, 'sleep', supersede)
    with pytest.raises(ValueError, match='superseded'):
        wait(s, first, 500)
    assert wait(s, second[0])['running'] and dispatches(p) == ['cont', 'stop', 'cont']


def test_stop_observation_failure_does_not_publish_terminal_success(owned):
    s, p = owned.session, owned.peer
    start = s.call('execution.continue')
    p.running, p.runstate = False, 'paused'
    def lost():
        raise TimeoutError('failed to enrich')
    p.on_monitor = lost
    with pytest.raises(TimeoutError, match='failed to enrich'):
        wait(s, start)
    assert len(owned.closed) == 1
    assert getattr(s, '_execution_rpc', None) is None


def test_replaced_machine_is_not_inspected_or_closed(owned):
    from types import SimpleNamespace
    s = owned.session
    start = s.call('execution.continue')
    s.vm = foreign = SimpleNamespace(operation_deadline=123)
    with pytest.raises(DebuggerError, match='original VM'):
        wait(s, start)
    assert vars(foreign) == {'operation_deadline': 123}
    assert len(owned.closed) == 1 and s._execution_rpc is None


@pytest.mark.parametrize('failure', [True, False])
def test_wait_uses_final_revision_only_after_pending_events(pending_dos, failure):
    o = pending_dos
    s = o.session
    start = s.call('execution.continue')
    op = s._execution_rpc
    o.finish()
    o.wire.events = [event(offset=0), event(offset=0)]
    def at_cut():
        assert op.result is None
        if failure:
            raise DebuggerError('failed final cut')
    o.wire.on_cut = at_cut
    if failure:
        with pytest.raises(DebuggerError):
            wait(s, start)
        assert op.result is None and s._execution_rpc is None
        assert o.process.terminates == o.process.waits == 1
    else:
        result = wait(s, start)
        assert result['state'] == 'exited'
        assert result['state_revision'] == o.vm.session_revision.snapshot()['state_revision']
        assert result == wait(s, start)
    assert len(o.wire.cuts) == 1


def test_step_request_refuses_pending_run_or_foreign_session(owned):
    s, p = owned.session, owned.peer
    for fields in ({'mode':'bad'}, {'mode':'into', 'count':1}, {'session_id':'foreign','mode':'into'}):
        with pytest.raises(ValueError):
            s.call('execution.step', fields)
    assert not p.commands
    op = s.call('execution.continue')
    with pytest.raises(ValueError):
        s.call('execution.step', {'mode':'over'})
    assert wait(s, op)['running']


def test_step_dispatches_once_and_retires_prior_pause(owned, monkeypatch):
    s, p = owned.session, owned.peer
    start = s.call('execution.continue')
    pause = s.call('execution.pause')
    assert wait(s, start) == wait(s, pause)
    steps = []
    def step(command, timeout_ms, **kwargs):
        steps.append(command)
        p.ip += 1
        return b'T05thread:01;', False

    monkeypatch.setattr(p, 'execute', step)
    result = s.call('execution.step', {'mode':'into', 'session_id':s.session_id})
    assert result['stop_reason']['kind'] == 'step'
    assert result['registers']['linear_pc'] == '0x20101'
    assert steps == ['s']
    for stale in (start, pause):
        with pytest.raises(ValueError, match='superseded'):
            wait(s, stale)
    assert steps == ['s']
