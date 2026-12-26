"""Z sampling of an authored DOS demo using immutable Rust-DOS stop records."""
from copy import deepcopy
from pathlib import Path
import sys
import time

import pytest

from fdisbull.z_rust_samples import sample_contexts
from fdisbull.rust_dos_probe import RustDOSProbe


def snapshot(index, reason, mode='real'):
    # The first interval starts partway through the guest millisecond.
    seq, op, ns, count, ip = (
        (5, 3, 505650, 0, '0100'),
        (8, 14, 1000050, 2262, '0112'),
        (10, 21, 2000550, 7100, '0117'),
    )[index]
    pc = '05AA:' + ip
    v86 = mode == 'v86'
    regs = dict(cs='05AA', ip=ip, eip='0000' + ip, esp='0000FFFE', flags='0202',
                eflags='00020202' if v86 else '00000202', cr0='00000011' if v86 else '00000010',
                system=dict(mode=mode, code32=False, cpl=3 if v86 else 0))
    stop = dict(type='paused', seq=seq, op=op, cause=op, reason=reason, registers=regs,
                cs_ip=pc, emu_ns=ns, icount=count)
    if reason == 'program_start':
        stop['program'] = dict(name='RAMP.COM', entry=pc, psp='05AA')
    if reason == 'request':
        stop.update(by=op + 1, cause=op + 1)
    if reason == 'breakpoint':
        stop['breakpoint'] = pc
    return dict(instance='0123456789abcdef', paused=True, state_seq=seq, stop_seq=seq,
                stop=stop, op=None, deterministic=dict(emulated_ms=index, until_ms=None),
                program='RAMP.COM', icount=count, cs_ip=pc, cpu_mode=mode, quiescent=True,
                input_queue=0, video=dict(mode='x', frame=[640, 400]),
                activity=dict(emulated_ns=ns, frames_drawn=0))


class Session:
    backend_name = 'rust-dos'
    deterministic = True
    run_id = 'a' * 32

    def __init__(self, initial='program_start', mode='real'):
        # Exercise the real transport budget without opening a connection.
        self.probe = RustDOSProbe(sys.executable, Path(__file__).parent, deterministic=True)
        self.current = snapshot(0, initial, mode)
        self.reads = 0
        self.advances = []
        self.replies = []

    def status(self):
        self.reads += 1
        return dict(deepcopy(self.current), state='paused' if self.current['paused'] else 'running',
                    run=self.run_id, live=True, backend=self.backend_name)

    def queue(self, reason='time', outcome='guest_time'):
        previous = self.replies[-1]['status'] if self.replies else self.current
        index = len(self.replies) + 1
        after = snapshot(index, reason, previous['cpu_mode'])
        start, end = previous['activity']['emulated_ns'], after['activity']['emulated_ns']
        result = dict(op=after['stop']['op'], outcome=outcome, state='paused', status=after,
                      stop=dict(format='fdisbull-debug-stop-1', trigger=outcome, source='owner',
                                context='dos-cpu', native_kind=reason, cpu_mode=after['cpu_mode']),
                      native_stop=deepcopy(after['stop']), deterministic=True, until_ms=index,
                      requested_guest_ms=1, guest_ms=1, guest_start_ns=start, guest_stop_ns=end,
                      guest_boundary_delta_ns=end - index * 1000000,
                      guest_elapsed_ms=(end - start) / 1000000, timed_out=outcome == 'timeout',
                      fast_forward_requested=False, fast_forward_effective=False, hook_hits=[],
                      run=self.run_id, backend=self.backend_name)
        self.replies.append(result)
        return result

    def _run_deterministic(self, *, guest_ms, timeout_ms, fast_forward, expected_stop):
        self.advances.append(deepcopy(expected_stop))
        if not self.replies:
            pytest.fail('Resumed a stop without another authorized advance')
        if guest_ms != 1 or fast_forward is not False or not 0 < timeout_ms <= 5000:
            pytest.fail('Expected one bounded normal-speed interval')
        result = self.replies.pop(0)
        self.current = deepcopy(result['status'])
        return result


@pytest.mark.parametrize('mode,flags', [('real', 0x202), ('v86', 0x20202)])
def test_each_advance_uses_the_previous_stop_and_reports_guest_time(mode, flags):
    session = Session(mode=mode)
    session.queue()
    session.queue()
    result = sample_contexts(session, probes=2)
    assert result['status'] == 'sampled' and result['completed_probes'] == 2
    assert [(s['state_seq'], s['stop']['op']) for s in session.advances] == [(5, 3), (8, 14)]
    rows = result['observations']
    assert [int(row['ip'], 16) for row in rows] == [0x100, 0x112, 0x117]
    assert all(row['cpu_mode'] == mode and int(row['flags'], 16) == flags for row in rows)
    assert rows[1]['observed_guest_ms'] == pytest.approx(0.4944)
    assert result['selector_candidates'] == []


@pytest.mark.parametrize('reason', ['request', 'breakpoint', 'time'])
def test_existing_stop_is_never_claimed_by_the_sampler(reason):
    session = Session(initial=reason)
    assert sample_contexts(session)['status'] == 'stopped'
    assert not session.advances


def test_running_guest_is_left_alone():
    session = Session()
    session.current.update(paused=False, stop=None, stop_seq=None)
    assert sample_contexts(session)['status'] == 'not_stopped'
    assert not session.advances


@pytest.mark.parametrize('reason,outcome', [('breakpoint', 'breakpoint'), ('request', 'timeout')])
def test_non_budget_stop_ends_sampling_even_at_the_clock_boundary(reason, outcome):
    session = Session()
    session.queue(reason, outcome)
    assert sample_contexts(session, probes=2)['status'] == 'stopped'
    assert len(session.advances) == 1


@pytest.mark.parametrize('damage', [
    lambda s: s['stop'].pop('reason'),
    lambda s: s['stop'].pop('registers'),
    lambda s: s['stop']['registers'].pop('eflags'),
    lambda s: s['stop'].update(seq=4),
    lambda s: s['stop'].update(emu_ns=0),
    lambda s: s['stop'].update(cs_ip='05AA:FFFF'),
    lambda s: s.update(state_seq=6),  # A later edit supersedes the pause.
    lambda s: s['stop']['registers']['system'].update(mode='v86'),
    lambda s: s['stop'].update(op=True),
    lambda s: s['stop']['program'].update(name='OTHER.COM'),
    lambda s: s['stop']['program'].update(entry='0000:0100'),
    lambda s: s.update(input_queue=1),
    lambda s: s.update(quiescent=False),
])
def test_missing_or_conflicting_initial_evidence_prevents_first_advance(damage):
    session = Session()
    damage(session.current)
    assert sample_contexts(session)['status'] in ('error', 'stopped')
    assert not session.advances


@pytest.mark.parametrize('damage', [
    lambda r: r.pop('op'),
    lambda r: r.update(op=3),
    lambda r: r.update(op=True),
    lambda r: r['status']['stop'].update(op=True),
    lambda r: r['status'].update(instance='5' * 16),
    lambda r: r['status'].update(state_seq=9),
    lambda r: r['status'].update(program='OTHER.COM'),
    lambda r: r['status'].update(op=22),
    lambda r: r['status'].update(input_queue=1),
    lambda r: r['status']['stop']['registers'].update(ip='0100'),
    lambda r: r.update(run='b' * 32),
    lambda r: r.update(guest_start_ns=0),
    lambda r: r['status'].update(instance='f' * 16),
    lambda r: r['status']['stop'].pop('registers'),
    lambda r: r['status']['stop'].update(reason='breakpoint'),
    lambda r: r['stop'].update(trigger='breakpoint'),
    lambda r: r.update(hook_hits=[{'hook_id': 'other'}]),
])
def test_guest_time_label_alone_cannot_authorize_another_advance(damage):
    session = Session()
    damage(session.queue())
    assert sample_contexts(session, probes=2)['status'] in ('error', 'stopped')
    assert len(session.advances) == 1


def test_final_journal_record_must_still_describe_the_live_guest():
    class ChangedSession(Session):
        def status(self):
            live = super().status()
            if self.advances:
                live['state_seq'] += 1
            return live

    session = ChangedSession()
    session.queue()
    assert sample_contexts(session, probes=1)['status'] in ('error', 'stopped')
    assert len(session.advances) == 1


def test_deadline_during_initial_status_prevents_advance(monkeypatch):
    session = Session()
    monkeypatch.setattr(time, 'monotonic', lambda: 10.0 + session.reads)
    assert sample_contexts(session, timeout_ms=10)['status'] == 'deadline'
    assert not session.advances


@pytest.mark.parametrize('options', [
    {'probes': 0}, {'probes': 65}, {'guest_ms': True}, {'guest_ms': 101},
    {'timeout_ms': 0}, {'timeout_ms': 60001},
])
def test_invalid_options_fail_before_contact(options):
    session = Session()
    with pytest.raises(ValueError):
        sample_contexts(session, **options)
    assert session.reads == 0 and not session.advances


def test_unattributable_pause_mode_is_rejected_before_contact():
    session = Session()
    session.deterministic = False
    with pytest.raises(ValueError):
        sample_contexts(session)
    assert session.reads == 0 and not session.advances


@pytest.mark.parametrize('active', [
    '_hooks', '_access_points', '_watch_ranges', '_layers', '_overlay', '_tap_owners',
    '_spatial_guard_active', '_spatial_guard_failed', '_keyboard_leases', '_mouse_leases',
])
def test_current_operation_keeps_control_of_the_guest(active):
    session = Session()
    setattr(session, active, True)
    assert sample_contexts(session)['status'] in ('error', 'stopped')
    assert not session.advances


def test_expired_wait_preserves_the_timer_that_won_the_pause_race():
    owner = Session()
    owner.queue()['status']['client_wait_timed_out'] = True
    result = sample_contexts(owner, probes=2)
    assert result['status'] == 'stopped'
    assert result['stop']['client_wait_timed_out'] is True
    assert result['stop']['kind'] == 'time' and len(owner.advances) == 1


@pytest.mark.parametrize('outer,expected', [(None, 10.25), (11.0, 10.25), (10.10, 10.10)])
def test_initial_and_final_transport_reads_share_the_tighter_deadline(monkeypatch, outer, expected):
    owner = Session()
    owner.queue()
    observed = []
    status = owner.status

    def read():
        observed.append(owner.probe._request_deadline)
        return status()

    monkeypatch.setattr(owner, 'status', read)
    monkeypatch.setattr(time, 'monotonic', lambda: 10.0)
    with owner.probe.request_budget(outer):
        assert sample_contexts(owner, probes=1, timeout_ms=250)['status'] == 'sampled'
        assert owner.probe._request_deadline == outer
    assert observed == [expected, expected]
    assert owner.probe._request_deadline is None


def test_expired_outer_budget_does_not_start_a_status_read():
    owner = Session()
    with owner.probe.request_budget(time.monotonic() - 1):
        result = sample_contexts(owner, probes=1)
    assert result['status'] == 'deadline'
    assert owner.reads == 0 and not owner.advances


class Ordinary(Session):
    """A server boundary with independent, deliberately uneven guest intervals."""
    deterministic = False

    def __init__(self, initial='program_start', *, reason='sample_time'):
        super().__init__(initial)
        self.current['deterministic'] = None
        self.probe.deterministic = False
        self.probe.native_instance = self.current['instance']
        self.probe.native_features = frozenset({'ordinary_sample_v1'})
        self.probe._json_request = self.send
        self.report = None
        self.reason = reason
        self.changed = lambda ack, report, live: None
        self.events = []
        self.closed = False
        self.history = []

    def _native_feature(self, key):
        return key in self.probe.native_features

    def send(self, method, path, payload=None, *, timeout, **options):
        from fdisbull.rust_dos_probe import RustDOSEditConflict
        assert timeout > 0
        self.history.append((method, path, self.probe._request_deadline))
        if method == 'GET' and path == '/api/status':
            return deepcopy(self.current)
        if method == 'GET' and path.startswith('/api/ops/'):
            assert path.startswith(f'/api/ops/{self.current["stop"]["op"]}?wait=')
            return deepcopy(self.report)
        assert (method, path) == ('POST', '/api/control/sample_context')
        assert payload == dict(guest_ms=1, instance='0123456789abcdef')
        assert options['if_state_seq'] == self.current['stop_seq']
        if self.reason == 'conflict':
            raise RustDOSEditConflict('lost entry')
        self.advances.append(self.current['stop_seq'])
        index = len(self.advances)
        if index > 2:
            pytest.fail('Unexpected extra advance')
        after = snapshot(index, self.reason)
        after['deterministic'] = None
        # Both intervals start partway through a guest millisecond. The
        # first one ends on a different batch than deterministic mode.
        prior, target, actual = [(505650, 1505650, 5100100), (5100100, 6100100, 6100100)][index-1]
        assert self.current['activity']['emulated_ns'] == prior
        stop = after['stop']
        op = stop['op']
        receipt = dict(guest_ms=1, start_ns=prior, target_ns=target)
        after['activity']['emulated_ns'] = actual
        stop.update(sample=deepcopy(receipt), emu_ns=actual)
        if self.reason == 'program_exit':
            after['program'] = ''
            stop['exit'] = dict(code=42, resident=False)
        self.current = after
        ack = dict(ok=True, op=op, req=op, paused=False, seq=stop['seq']-1,
                   state_seq=stop['seq']-1, sample=deepcopy(receipt))
        self.report = dict(kind='resume', state='stopped', op=op, start_seq=ack['seq'], end_seq=stop['seq'],
                           superseded_by=None, error=None, stop=deepcopy(stop), end=deepcopy(stop))
        self.changed(ack, self.report, self.current)
        return ack

    def _stop_outcome(self, status, reason):
        return 'guest_exit' if reason == 'program_exit' else reason

    def _describe_run_stop(self, result):
        assert result['fast_forward_requested'] is result['fast_forward_effective'] is False

    def _execution_event(self, name, result):
        assert name == 'run'
        self.events.append(deepcopy(result))

    def _close_after_error(self, error):
        self.closed = True


def test_ordinary_samples_start_from_the_previous_actual_guest_time():
    owner = Ordinary()
    with owner.probe.request_budget(time.monotonic() + 3):
        outer = owner.probe._request_deadline
        got = sample_contexts(owner, probes=2)
        assert outer == owner.probe._request_deadline
        assert all(row[2] == outer for row in owner.history)
    assert got['status'] == 'sampled' and got['clock'] == 'ordinary' and not got['errors']
    assert owner.advances == [5, 8]
    assert [row['guest_ns'] for row in got['observations']] == [505650, 5100100, 6100100]
    assert [row['guest_target_ns'] for row in got['observations'][1:]] == [1505650, 6100100]
    assert [row['observed_guest_ms'] for row in got['observations'][1:]] == [4.59445, 1.0]
    assert [item['guest_boundary_delta_ns'] for item in owner.events] == [3594450, 0]
    again = sample_contexts(owner)
    assert again['status'] == 'stopped' and again['completed_probes'] == 0
    assert owner.advances == [5, 8]


@pytest.mark.parametrize('change', [
    lambda a, r, s: a.update(op=True),
    lambda a, r, s: a.update(req=a['op'] + 1),
    lambda a, r, s: a.update(state_seq=5),
    lambda a, r, s: a['sample'].update(guest_ms=True),
    lambda a, r, s: r.update(op=13),
    lambda a, r, s: r.update(start_seq=6),
    lambda a, r, s: r.update(end_seq=7),
    lambda a, r, s: r.update(superseded_by=19),
    lambda a, r, s: r.update(state='cancelled'),
    lambda a, r, s: r['end'].update(op=18),
    lambda a, r, s: r['stop']['registers'].update(cs='0000'),
    lambda a, r, s: s.update(deterministic={}),
    lambda a, r, s: s.update(instance='fedcba9876543210'),
    lambda a, r, s: s.update(state_seq=9),
    lambda a, r, s: s.update(input_queue=1),
    lambda a, r, s: s.update(op=14),
    lambda a, r, s: s['stop']['registers'].update(ip='0113'),
    lambda a, r, s: s['activity'].update(emulated_ns=5100101),
    lambda a, r, s: [x.pop('sample') for x in [r['stop'], r['end'], s['stop']]],
    lambda a, r, s: [x.update(cause=15) for x in [r['stop'], r['end'], s['stop']]],
    lambda a, r, s: [x.update(by=15) for x in [r['stop'], r['end'], s['stop']]],
    lambda a, r, s: [x['sample'].update(target_ns=1000000) for x in [r['stop'], r['end'], s['stop']]],
])
def test_no_further_advance_on_ambiguous_ordinary_ownership(change):
    owner = Ordinary()
    owner.changed = change
    result = sample_contexts(owner, probes=2)
    assert result['status'] == 'error' and result['errors'][0]['phase'] == 'run'
    assert owner.advances == [5] and not owner.events
    assert len(result['observations']) == 1 and result['completed_probes'] == 0


@pytest.mark.parametrize('reason', ['breakpoint', 'request', 'watchpoint', 'program_exit'])
def test_ordinary_stop_wins_even_after_the_requested_guest_interval(reason):
    owner = Ordinary(reason=reason)
    result = sample_contexts(owner)
    assert result['status'] == 'stopped' and result['completed_probes'] == 1
    assert result['stop']['kind'] == reason and not result['errors']
    assert len(result['observations']) == (1 if reason == 'program_exit' else 2)
    assert owner.advances == [5]


def test_ordinary_interval_requires_a_still_current_initial_pause():
    owner = Ordinary(reason='conflict')
    result = sample_contexts(owner)
    assert result['status'] == 'error' and not owner.advances
    assert [h[0] for h in owner.history] == ['GET', 'POST']
    owner = Ordinary()
    owner.probe.native_features = frozenset()
    with pytest.raises(ValueError, match='ordinary_sample_v1'):
        sample_contexts(owner)
    assert owner.reads == 0 and not owner.history


def test_lost_reply_is_never_replayed_even_if_the_guest_has_stopped():
    owner = Ordinary()

    def lost(*args):
        raise TimeoutError('missing acknowledgement')

    owner.changed = lost
    got = sample_contexts(owner, probes=2)
    assert got['status'] == 'deadline' and len(got['observations']) == 1
    assert not owner.closed and owner.advances == [5]
    assert [h[0] for h in owner.history] == ['GET', 'POST', 'GET']
    assert owner.history[-1][-1] is None and owner.probe._request_deadline is None


@pytest.mark.parametrize('replacement', [False, True])
def test_uncertain_dispatch_does_not_send_a_blind_pause(replacement):
    owner = Ordinary()

    def pending(ack, report, live):
        report['state'] = 'pending'
        live.update(paused=False, op=99 if replacement else 14)

    owner.changed = pending
    got = sample_contexts(owner)
    assert got['status'] == 'deadline' and owner.advances == [5]
    assert owner.closed is (not replacement)
    assert [h[1] for h in owner.history if h[0] == 'POST'] == ['/api/control/sample_context']


@pytest.mark.parametrize('guest_ms', [True, 1.0, 0, -1, 101])
def test_ordinary_request_is_checked_before_dispatch(guest_ms):
    probe = Ordinary().probe
    payload = dict(guest_ms=guest_ms, instance=probe.native_instance)
    with pytest.raises(ValueError, match='1..100'):
        probe.native_control('sample_context', payload, if_state_seq=5, timeout=1)


@pytest.mark.parametrize('replacement', [False, True])
def test_lost_ack_waits_read_only_and_never_closes_a_successor(replacement):
    owner = Ordinary()

    def wire(method, path, *args, **options):
        reply = owner.send(method, path, *args, **options)
        if method == 'POST':
            owner.current.update(paused=False, op=14)
            raise TimeoutError('lost acknowledgement')
        if path.startswith('/api/ops/'):
            assert path == '/api/ops/14?wait=1000'
            owner.current.update(paused=not replacement, op=15 if replacement else None)
        return reply

    owner.probe._json_request = wire
    result = sample_contexts(owner, probes=2)
    assert result['status'] == 'deadline' and result['completed_probes'] == 0
    assert not owner.closed and owner.advances == [5]
    assert [method for method, _, _ in owner.history] == ['GET', 'POST', 'GET', 'GET', 'GET']
    assert not owner.events and len(result['observations']) == 1
    assert owner.current['paused'] is (not replacement)
    assert owner.current['op'] == (15 if replacement else None)


def test_ordinary_timer_requires_fresh_registers_until_final_confirmation():
    class Changed(Ordinary):
        def status(self):
            view = super().status()
            if self.advances:
                view['stop']['registers']['eflags'] = '00000203'
            return view

    owner = Changed()
    result = sample_contexts(owner, probes=1)
    assert result['status'] == 'error' and result['errors'][0]['phase'] == 'confirmation'
    assert owner.advances == [5]
    assert result['observations'][-1]['flags'] == '00000202'


def test_ordinary_timer_cannot_claim_the_prior_floor_as_its_target():
    owner = Ordinary()

    def early(ack, report, live):
        live['activity']['emulated_ns'] = 1000050
        for stop in [report['stop'], report['end'], live['stop']]:
            stop['emu_ns'] = 1000050

    owner.changed = early
    result = sample_contexts(owner)
    assert result['status'] == 'error' and owner.advances == [5]
    assert 'sample time' in result['errors'][0]['reason']
    assert not owner.events


@pytest.mark.parametrize('initial', ['request', 'breakpoint', 'watchpoint', 'time', 'sample_time'])
def test_ordinary_sampling_preserves_an_existing_stop_without_a_control_request(initial):
    owner = Ordinary(initial)
    result = sample_contexts(owner)
    assert result['status'] == 'stopped' and result['stop']['kind'] == initial
    assert not owner.history and not owner.advances
    assert result['observations'][0]['state_seq'] == 5
