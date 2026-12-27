"""Host checks at the QMP, CPU and serial boundaries of the DOS sampler."""
import time

import pytest

from fdisbull.qemu_clock import VIRTUAL_CLOCK_COMMANDS
from fdisbull.z_qemu_samples import sample_contexts
from test_qemu_dos_async_resume import owned
from test_qemu_dos_timing_rpc import timer
from test_qemu_register_rpc import _BANK, _MONITOR


@pytest.fixture
def probe(timer, monkeypatch):
    peer, s, clock = timer.peer, timer.session, timer.clock
    s.capabilities.update(dos_run_guest_ms=True, dos_process_observation=True, virtual_clock_budget=True)
    s._process['entry'] = dict(cs=0x2000, ip=0x100)
    s.vm.qmp_commands = VIRTUAL_CLOCK_COMMANDS
    timer.dispatches = []
    timer.cancel_timeout = False
    timer.reply = b'T02thread:1;'
    original = peer.call

    def call(command, arguments=None, **kwargs):
        if command == 'human-monitor-command':
            return _MONITOR
        if command == 'x-fdisbull-arm-clock-budget':
            start = clock['virtual-ns']
            clock.update({'budget-state': 'armed', 'budget-token': arguments['token'],
                          'budget-start-ns': start, 'budget-deadline-ns': start + arguments['delta-ns']})
            clock.pop('budget-fired-ns', None)
            clock.pop('budget-stopped-ns', None)
            return dict(clock)
        if command == 'x-fdisbull-cancel-clock-budget':
            if timer.cancel_timeout:
                raise TimeoutError('authored timer cleanup timeout')
            return dict(clock)
        return original(command, arguments, **kwargs)

    def execute(command, timeout_ms):
        assert command == 'c'
        timer.dispatches.append(timeout_ms)
        now = clock['budget-deadline-ns'] + 64
        clock.update({'budget-state': 'stopped', 'budget-stopped-ns': now,
                      'budget-fired-ns': now, 'virtual-ns': now})
        return timer.reply, False

    monkeypatch.setattr(peer, 'call', call)
    monkeypatch.setattr(peer, 'registers', lambda: dict(_BANK))
    monkeypatch.setattr(peer, 'execute', execute)
    return timer


def test_shared_deadline_observes_initial_and_each_measured_stop(probe):
    s = probe.session
    s._rpc_deadline = time.monotonic() + 2
    bound = s._rpc_deadline
    result = sample_contexts(s, probes=2, guest_ms=2, linear_bytes=2)
    assert result['status'] == 'sampled', result['errors']
    assert len(probe.dispatches) == 2 and max(probe.dispatches) <= 2000
    assert s._rpc_deadline == bound
    rows = result['observations']
    assert [row['guest_ns'] for row in rows] == [1_234_999_999, 1_237_000_063, 1_239_000_127]
    assert all(row['linear_ip_probe']['hex'] == '0000' for row in rows)
    assert s.call('session.status')['last_stop']['kind'] == 'guest_time'


def test_memory_integrity_error_must_end_sampling_before_run(probe, monkeypatch):
    s = probe.session
    read = s.memory
    monkeypatch.setattr(s, 'memory', lambda *a, **p: dict(read(*a, **p), length=100))
    result = sample_contexts(s, linear_bytes=2)
    assert result['status'] == 'error' and not probe.dispatches
    assert result['errors'] == [dict(probe=0, phase='linear_ip_probe', reason='DebuggerError')]


def test_timer_cleanup_error_keeps_bounded_unverified_stop_and_never_retries(probe):
    probe.session.breakpoint(0x20100)
    probe.reply = b'T05thread:1;'
    probe.cancel_timeout = True
    result = sample_contexts(probe.session, probes=3)
    assert result['status'] == 'deadline' and len(probe.dispatches) == 1 and probe.closed
    assert result['errors'] == [dict(probe=1, phase='run', reason='TimeoutError')]
    assert result['unverified_stop'] == dict(kind='breakpoint', address='0x20100')
    assert not result['completed_probes'] and len(result['observations']) == 1


@pytest.mark.parametrize('field', ['run', 'registers', 'native_outcome', 'requested', 'elapsed', 'epoch',
                                   'ms', 'start', 'delta', 'domain', 'hook', 'input', 'deadline', 'stop'])
def test_inconsistent_interval_never_dispatches_another_probe(probe, monkeypatch, field):
    s = probe.session
    advance = s.run

    def drift(**options):
        run = advance(**options)
        changes = {'run': {'run': 'other'}, 'registers': {'registers': {}},
                   'native_outcome': {'native_outcome': 'breakpoint'}, 'requested': {'requested_guest_ms': 11},
                   'elapsed': {'guest_elapsed_ns': 8}, 'ms': {'guest_elapsed_ms': 8},
                   'domain': {'clock_domain': 'wrong'}, 'hook': {'hook_hits': [{}]},
                   'input': {'input_delivery': {'requires_resolution': True}},
                   'deadline': {'deadline_reached': False}}
        if field == 'stop':
            run['session']['stop_reason']['native_reply'] = 'T05thread:1;'
        elif field not in changes:
            key = {'start': 'start_ns', 'epoch': 'epoch', 'delta': 'requested_delta_ns'}[field]
            run['clock_budget'][key] += 1
        else:
            run.update(changes[field])
        return run

    monkeypatch.setattr(s, 'run', drift)
    result = sample_contexts(s, probes=2)
    assert result['status'] == 'error' and len(probe.dispatches) == 1
    assert len(result['observations']) == 1


@pytest.mark.parametrize('field', ['owner', 'process', 'revision', 'status', 'session', 'startup', 'timer',
                                   'clock', 'size', 'address', 'digest', 'capture', 'deadline'])
def test_bad_stopped_response_prevents_first_continue(probe, monkeypatch, field):
    s = probe.session
    original = s.call

    def corrupt(method, params):
        row = original(method, params)
        if method == 'session.status':
            if field == 'status':
                row['state_revision'] += 1
            elif field == 'startup':
                row['last_stop']['address']['offset'] = '0x00000011'
            elif field == 'timer':
                row['last_stop'] = dict(kind='guest_time', clock_epoch=47, virtual_ns=23,
                                        address=dict(space='linear', offset='0x20100'))
        if method == 'execution.timing':
            if field == 'clock':
                row['guest_ticks_source'] = 'host'
            elif field == 'revision':
                row['state_revision'] += 1
            elif field == 'session':
                row['session_id'] = 'other'
        if method == 'memory.read':
            if field == 'owner':
                s.vm.gdb = object()
            elif field == 'process':
                s._runtime_epoch = 'other'
            elif field == 'deadline':
                s._deadline = time.monotonic() - 1
            elif field == 'size':
                row['byte_count'] += 1
            elif field == 'address':
                row['address']['offset'] = '0x00000200'
            elif field == 'digest':
                row['sha256'] = 'unverified'
            elif field == 'capture':
                row['capture_epoch'] = 'other'
        return row

    monkeypatch.setattr(s, 'call', corrupt)
    result = sample_contexts(s, probes=1, linear_bytes=4)
    assert result['status'] == ('deadline' if field == 'deadline' else 'error')
    assert not probe.dispatches


def test_unknown_initial_reason_does_not_resume(probe):
    probe.session._checkpoint_entry_clean = False
    result = sample_contexts(probe.session)
    assert result['status'] == 'stopped' and result['stop']['kind'] == 'unknown'
    assert not probe.dispatches


def test_existing_control_and_private_or_unrelated_watch_aliases_are_distinct(probe):
    s = probe.session
    public = s.breakpoint(0x20109, access='w')['breakpoint_id']
    other = s.breakpoint(0x20100)['breakpoint_id']
    hidden = s._create_machine_breakpoint(0x20109, access='w', length=1, owner='automatic-runtime-tracking')
    probe.reply = b'T05thread:1;watch:20109;'
    first = sample_contexts(s, probes=2)
    assert first['stop']['breakpoint_ids'] == [public]
    assert first['stop']['watch_access'] == 'w' and first['stop']['watched_address'] == '0x20109'
    assert hidden['breakpoint_id'] != public != other
    first['stop']['breakpoint_ids'].clear()
    held = sample_contexts(s)
    assert held['stop']['breakpoint_ids'] == [public] and len(probe.dispatches) == 1


def test_unknown_address_is_distinct_from_a_failed_debugger_read(probe, monkeypatch):
    original = probe.session.call

    def read(method, params):
        if method == 'memory.read':
            raise ValueError('numeric IP is outside permitted RAM')
        return original(method, params)

    monkeypatch.setattr(probe.session, 'call', read)
    result = sample_contexts(probe.session, probes=1, linear_bytes=4)
    assert result['status'] == 'sampled' and len(probe.dispatches) == 1
    assert all(row['linear_ip_probe']['status'] == 'unresolved' for row in result['observations'])
