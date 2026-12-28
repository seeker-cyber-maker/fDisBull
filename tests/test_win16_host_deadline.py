"""Host-only Win16 deadline and pending event contracts."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from fdisbull import win16_debugger as adapter


def session_at_deadline(monkeypatch, kind, times):
    clock = iter(times)
    monkeypatch.setattr(adapter, 'time', SimpleNamespace(monotonic=lambda: next(clock)))
    session = adapter.Win16DebugSession.__new__(adapter.Win16DebugSession)
    session.run_id = 'authored'
    session._validate_controls = lambda: None
    session._windows_state_changed = lambda: None
    session._refresh_spectator_after_stop = lambda result: pytest.fail('No capture on an expired wait')
    session.project_address = lambda addr: pytest.fail('No selector request on an expired wait')
    session._event = lambda name, result: None
    state = dict(state='stopped', stop_reason=dict(kind=kind, address='0x1234', thread=8),
                 pause_helper=dict(sequence=3, pending=False, verified_breakpoint=True))
    if kind == 'exception':
        state['stop_reason'].update(exception_code=1, first_chance=1)
    calls = []

    def call(method, *args, **kwargs):
        calls.append(method)
        assert method == 'status' and len(calls) == 1
        return state

    session.call = call
    return session, state, calls


@pytest.mark.parametrize('method', ['run', 'step', 'scene'])
@pytest.mark.parametrize('kind', ['exception', 'exited', 'entry', 'step'])
def test_expired_wait_preserves_terminal_event_and_never_reuses_a_pause(monkeypatch, method, kind):
    session, reply, calls = session_at_deadline(monkeypatch, kind, [0, 2, 2])
    original = deepcopy(reply)
    expected = kind if kind in ('exception', 'exited') else 'timeout'
    if method == 'scene':
        state = session._scene_slice(1000)
    else:
        result = getattr(session, method)(timeout_ms=1000)
        assert result['outcome'] == expected
        if method == 'step':
            assert result['executed'] == 0 and result['completed'] is False
        state = result['session']
    assert calls == ['status'] and reply == original
    stop = state['stop_reason']
    assert stop['kind'] == expected and stop['host_deadline_expired'] is True
    assert stop['native_budget_pause'] is False
    if expected == 'timeout':
        assert stop['native_kind'] == kind
    else:
        assert original['stop_reason'].items() <= stop.items()


def test_win16_budget_spent_reading_instruction_never_dispatches_or_counts_step(monkeypatch):
    session, _, calls = session_at_deadline(monkeypatch, 'exception', [0, 0, 2])
    session.registers = lambda: dict(linear_ip='0x1234', cpu_mode='protected32')
    session._read_runtime = lambda start, length: bytes(length)
    result = session.step(timeout_ms=1000)
    assert calls == ['status']
    assert result['outcome'] == 'exception'
    assert result['session']['stop_reason']['host_deadline_expired']
    assert not result['completed'] and result['events'] == []


def test_dispatched_slice_returns_exception_while_helper_is_pending(monkeypatch):
    session, reply, calls = session_at_deadline(monkeypatch, 'exception', [0, 0])
    reply['pause_helper'].update(pending=True, verified_breakpoint=False)

    def call(method, params, **limits):
        calls.append((method, params, limits))
        assert len(calls) == 1
        return reply

    session.call = call
    assert session._scene_slice(900, 1200) == reply
    assert calls == [('slice', {'timeout_ms': 900}, {'timeout_ms': 1200})]
    assert 'host_deadline_expired' not in reply['stop_reason']
