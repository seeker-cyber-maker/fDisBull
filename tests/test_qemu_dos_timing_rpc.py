"""Virtual-clock observations from a stopped local DOS process."""
import time

import pytest

from fdisbull.dosbox_rpc import DebuggerError
from fdisbull.qemu_clock import machine_clock_configuration
from test_qemu_dos_async_resume import owned


@pytest.fixture
def timer(owned, monkeypatch):
    peer = owned.peer
    owned.vm.machine_configuration['clock_profile'] = machine_clock_configuration('virtual', 1)
    owned.session.capabilities['source_trace_clock'] = True
    original = peer.call
    owned.clock = {
        'api-version': 1, 'virtual-ns': 1_234_999_999, 'epoch': 47,
        'budget-state': 'idle', 'budget-supported': True, 'pending-stop': False,
        'running': False, 'status': 'paused',
    }
    owned.times = []
    owned.on_clock = None

    def call(command, arguments=None, **kwargs):
        if command == 'query-replay':
            return dict(mode='none', icount=721)
        if command == 'x-fdisbull-query-clock':
            owned.times.append(peer.operation_deadline)
            if owned.on_clock:
                owned.on_clock()
            return dict(owned.clock)
        return original(command, arguments, **kwargs)

    monkeypatch.setattr(peer, 'call', call)
    return owned


def test_timing_reports_native_clock_not_instruction_count_or_host_time(timer):
    s = timer.session
    caps = s.call('agent.capabilities')['timing']
    assert caps == dict(guest_ticks=True, fast_forward=False, stopped_only=True, source='QEMU_CLOCK_VIRTUAL')
    before = s.call('execution.timing', dict(session_id=s.session_id))
    assert before['virtual_ns'] == 1_234_999_999 and before['guest_ticks'] == 1234
    assert before['guest_ticks_source'] == caps['source'] and before['guest_ticks_unit'] == 'ms'
    assert before['session_id'] == s.session_id
    assert all(before[k] is None for k in ('fast_forward', 'cpu_cycle_max', 'cpu_cycle_auto_adjust',
                                           'cpu_cycle_auto_detect', 'cpu_cycle_auto_adjust_skipped'))
    timer.clock['virtual-ns'] += 1
    after = s.call('execution.timing')
    assert after['guest_ticks'] == 1235 and after['virtual_ns'] == 1_235_000_000
    assert after['clock_sequence'] == before['clock_sequence'] + 1
    assert after['state_revision'] == before['state_revision'] and after['clock_epoch'] == before['clock_epoch']
    assert len(timer.times) == 2 and all(type(t) is float for t in timer.times)
    assert not timer.peer.requests and not timer.peer.reads
    assert timer.peer.operation_deadline is None and s._deadline is None


@pytest.mark.parametrize('profile', ['standard', 'instruction', None])
def test_timing_profile_must_offer_a_native_virtual_clock(owned, profile):
    if profile:
        owned.vm.machine_configuration['clock_profile'] = machine_clock_configuration(profile, 1)
    s = owned.session
    assert s.call('agent.capabilities')['timing']['guest_ticks'] is False
    with pytest.raises(ValueError, match='virtual clock'):
        s.call('execution.timing')
    assert not owned.peer.commands


@pytest.mark.parametrize('args', [
    {'session_id': 'other'}, {'guest_ms': 1}, {'fast_forward': False}, {'fast_forward': True},
    {'fast_forward': 0}, {'clock': 'virtual'}, {'deadline': 5000},
])
def test_unsupported_speed_requests_do_not_touch_the_vm(timer, args):
    with pytest.raises(ValueError):
        timer.session.call('execution.timing', args)
    assert not timer.peer.commands and not timer.times


@pytest.mark.parametrize('problem', ['running', 'revision', 'transport', 'deadline', 'epoch', 'backward'])
def test_uncertain_clock_is_never_reported_or_retried(timer, problem):
    s = timer.session
    s.call('execution.timing')
    if problem == 'running':
        timer.peer.running = True
    elif problem == 'revision':
        timer.on_clock = s.vm.session_revision.effect
    elif problem == 'transport':
        timer.on_clock = lambda: setattr(timer.peer, 'socket', object())
    elif problem == 'deadline':
        timer.on_clock = lambda: setattr(s, '_rpc_deadline', time.monotonic() - 1)
    elif problem == 'epoch':
        timer.clock['epoch'] += 1
    else:
        timer.clock['virtual-ns'] -= 1
    with pytest.raises((DebuggerError, ValueError, TimeoutError)):
        s.call('execution.timing')
    assert len(timer.times) == (1 if problem == 'running' else 2)
    assert not timer.peer.requests and not timer.peer.reads
    assert not any(op in ('stop', 'cont') for op, _, _ in timer.peer.commands)
    assert timer.closed == ([True] if problem in ('epoch', 'backward') else [])
