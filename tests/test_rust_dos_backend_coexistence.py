"""The combined debugger must keep existing opt-in backends and application defaults."""
from types import SimpleNamespace

import pytest

from fdisbull import cli, debugger, doctor
from fdisbull.project import Project


@pytest.mark.parametrize('name, option', [
    ('qemu-dos', '--qemu-clock'), ('rust-dos', '--deterministic'),
    ('qemu-chip8', '--qemu-checkpoint-tool'), ('scummvm-gob', '--game-id'),
])
def test_debug_parser_keeps_each_backend(name, option):
    parser = cli.parser()
    params = ['debug', 'fixture', '--executable', 'local', '--game-dir', 'scratch', '--backend', name]
    values = {'--qemu-clock': 'virtual', '--qemu-checkpoint-tool': 'tool', '--game-id': 'gob:lit'}
    row = parser.parse_args(params + [option] + ([values[option]] if option in values else []))
    assert row.backend == name
    assert getattr(row, option[2:].replace('-', '_')) == values.get(option, True)


@pytest.mark.parametrize('method, member', [
    ('debug-loader-control', 'loader_control'), ('debug-loader-events', 'loader_events'),
    ('debug-thread-info', 'thread_info'), ('debug-chip8-environment', 'chip8_environment'),
    ('debug-tracking', 'tracking_status'), ('debug-screen-text', 'screen_text'),
    ('debug-input-result', 'input_result'), ('debug-mouse-down', 'mouse_down'),
])
def test_workspace_keeps_both_method_tables(tmp_path, method, member):
    workspace = debugger.DebugWorkspace()
    project = SimpleNamespace(path=tmp_path.resolve())
    instance = SimpleNamespace(project=project)
    sentinel = object()
    setattr(instance, member, lambda: sentinel)
    workspace.sessions['owned'] = instance
    assert workspace.invoke(method, tmp_path, {'run': 'owned'}) is sentinel
    with pytest.raises(ValueError, match='not owned'):
        workspace.invoke(method, tmp_path / 'other', {'run': 'owned'})


def test_movement_predicate_is_distinct_from_execution_context(tmp_path):
    workspace = debugger.DebugWorkspace()
    project = SimpleNamespace(path=tmp_path.resolve())
    selected = SimpleNamespace(move=lambda: 'alternate')
    session = SimpleNamespace(project=project, move=lambda context: context,
                              context=lambda name: selected if name == 'alternate' else None)
    workspace.sessions[1] = session
    predicate = {'field': 'scene', 'equals': 3}
    assert workspace.invoke('debug-move', tmp_path, {'run': 1, 'context': predicate}) is predicate
    assert workspace.invoke('debug-move', tmp_path, {'run': 1, 'context': 'alternate'}) == 'alternate'


@pytest.mark.parametrize('backend, option', [
    ('qemu-dos', {'native_extensions': True}), ('qemu-chip8', {'real_mode': True}),
    (None, {'deterministic': True}), ('dosbox', {'guest_dir': 'folder'}),
    ('rust-dos', {'qemu_clock': 'virtual'}), ('rust-dos', {'dos_arguments': ['a']}),
    ('rust-dos', {'qemu_checkpoint_tool': 'alternate'}), ('rust-dos', {'real_mode': 1}),
])
def test_foreign_options_are_refused_before_opening_a_backend(backend, option):
    project = SimpleNamespace(meta={'format': 'COM', 'filename': 'fixture.com'})
    with pytest.raises(ValueError, match='requires?|Rust-DOS'):
        Project.debugger(project, 'unused', 'unused', backend=backend, **option)


def test_explicit_dos_session_and_rust_session_are_distinct(monkeypatch):
    from fdisbull import rust_dos_backend, rust_dos_le
    project = SimpleNamespace(meta={'format': 'COM', 'filename': 'fixture.com'})
    def capture(name):
        return lambda *args, **kwargs: (name, kwargs)
    monkeypatch.setattr(debugger, 'DebugSession', capture('dosbox'))
    monkeypatch.setattr(rust_dos_backend, 'RustDOSSession', capture('rust-dos'))
    monkeypatch.setattr(rust_dos_le, 'RustDOSLESession', capture('rust-dos-le'))
    assert Project.debugger(project, 'app', 'scratch', backend='dosbox')[0] == 'dosbox'
    name, opts = Project.debugger(project, 'app', 'scratch', backend='rust-dos', deterministic=True)
    assert name == 'rust-dos' and opts['deterministic'] and not opts['native_extensions']
    project.meta['format'] = 'LE'
    assert Project.debugger(project, 'app', 'scratch', backend='rust-dos')[0] == 'rust-dos-le'


def test_doctor_checks_foreign_options_before_dispatch():
    with pytest.raises(ValueError, match='native_extensions'):
        doctor.doctor(backend='qemu-dos', executable='unused', native_extensions=True)
    with pytest.raises(ValueError, match='qemu_transport'):
        doctor.doctor(backend='rust-dos', executable='unused', qemu_transport='pipe')


@pytest.mark.parametrize('project_address', [None, 0, 0x1200])
def test_memory_difference_preserves_the_address_domain(project_address):
    from fdisbull.debug_experiments import compare_trials

    def trial(data):
        return dict(ok=True, registers={}, traces=[], screenshots=[],
                    memory=[dict(project_address=project_address, address='0100:0120', hex=data)])

    before = trial('0000000000')
    assert compare_trials(before, before)['memory'] == []
    row, = compare_trials(before, trial('ff00010200'))['memory']
    if project_address is None:
        assert row == dict(observation=0, address='0100:0120',
                           baseline_hex='0000000000', layer_hex='ff00010200')
    else:
        assert row['address'] == project_address
        assert row['changed'] == dict(runs=[dict(offset=0, length=1), dict(offset=2, length=2)],
                                      run_count=2, changed_bytes=3, runs_truncated=False)


def test_tracking_is_read_only_and_reports_the_actual_session(tmp_path):
    from fdisbull.rust_dos_backend import RustDOSSession

    rust = object.__new__(RustDOSSession)
    rust.project = SimpleNamespace(path=tmp_path.resolve())
    workspace = debugger.DebugWorkspace()
    workspace.sessions['owned'] = rust
    before = dict(vars(rust))
    unavailable = debugger.DebugSession.tracking_status(SimpleNamespace())
    assert unavailable['enabled'] is False and unavailable['state'] == 'not-available'
    assert unavailable['current_bindings'] == 0
    assert rust.tracking_status() == unavailable
    assert workspace.invoke('debug-tracking', tmp_path, {'run': 'owned'}) == unavailable
    assert vars(rust) == before

    active = object()
    supported = SimpleNamespace(_automatic_runtime_tracker=SimpleNamespace(status=lambda: active))
    assert debugger.DebugSession.tracking_status(supported) is active


def _closing_workspace(tmp_path, receipt, *, backend='rust-dos', error=None):
    closed = []
    project = SimpleNamespace(path=tmp_path.resolve(), __exit__=lambda: closed.append('project'))

    def close():
        closed.append('session')
        if error is not None:
            raise error
        return receipt

    workspace = debugger.DebugWorkspace()
    workspace.sessions['run'] = SimpleNamespace(project=project, close=close, backend_name=backend)
    return workspace, closed


@pytest.mark.parametrize('closed, reaped, code', [(True, True, 0), (True, True, -6),
                                                 (False, True, 1), (True, False, None)])
def test_rust_stop_keeps_the_three_field_reply(tmp_path, closed, reaped, code):
    receipt = dict(closed=closed, process_reaped=reaped, returncode=code)
    workspace, calls = _closing_workspace(tmp_path, receipt)
    result = workspace.invoke('debug-stop', tmp_path, {'run': 'run'})
    assert result == {'run': 'run', 'closed': closed, 'process_reaped': reaped}
    assert workspace.sessions == {}
    with pytest.raises(ValueError, match='not owned'):
        workspace.invoke('debug-stop', tmp_path, {'run': 'run'})
    assert calls == ['session', 'project']


@pytest.mark.parametrize('receipt', [
    None, {}, {'closed': True, 'already_closed': True},
    {'closed': 'false', 'process_reaped': True, 'returncode': 0},
    {'closed': True, 'process_reaped': 1, 'returncode': 0},
    {'closed': True, 'process_reaped': True, 'returncode': None},
    {'closed': True, 'process_reaped': True, 'returncode': False},
    {'closed': True, 'process_reaped': False, 'returncode': 0},
    {'closed': True, 'process_reaped': True},
])
def test_ambiguous_rust_close_never_invents_a_success(tmp_path, receipt):
    workspace, calls = _closing_workspace(tmp_path, receipt)
    with pytest.raises(ValueError, match='Rust-DOS close receipt'):
        workspace.invoke('debug-stop', tmp_path, {'run': 'run'})
    assert workspace.sessions == {} and calls == ['session', 'project']


@pytest.mark.parametrize('backend', ['dosbox', 'rust-dos'])
def test_interrupted_typed_receipt_survives(tmp_path, backend):
    failure = TimeoutError('fixture')
    failure.receipt = dict(closed=False, status='interrupted', process_reaped=False)
    workspace, calls = _closing_workspace(tmp_path, None, backend=backend, error=failure)
    result = workspace.invoke('debug-stop', tmp_path, {'run': 'run'})
    assert result['receipt'] is failure.receipt
    assert result['closed'] is False and result['status'] == 'interrupted'
    assert not result['process_reaped']
    assert workspace.sessions == {} and calls == ['session', 'project']


@pytest.mark.parametrize('has_receipt', [False, True])
def test_rust_close_error_propagates_when_status_is_unknown(tmp_path, has_receipt):
    error = TimeoutError('fixture')
    if has_receipt:
        error.receipt = dict(closed=True, process_reaped=True, returncode=0)
    workspace, calls = _closing_workspace(tmp_path, None, error=error)
    with pytest.raises(TimeoutError, match='fixture'):
        workspace.invoke('debug-stop', tmp_path, {'run': 'run'})
    assert workspace.sessions == {} and calls == ['session', 'project']


def test_failed_dos_step_preserves_original_error_when_shutdown_fails(monkeypatch):
    from contextlib import nullcontext
    from unittest.mock import Mock
    from fdisbull import debug_dos_step
    from fdisbull.dosbox_rpc import DOSBoxRPC, DebuggerShutdownError

    original = RuntimeError('lost step reply')
    receipt = {'closed': False, 'status': 'interrupted'}
    dispatched, closes = [], []
    session = SimpleNamespace(closed=False, metadata={'backend': 'dosbox'},
                               rpc=Mock(spec=DOSBoxRPC), run_id='run', _hooks=None,
                               _layers=None, close_receipt=None)

    def close():
        closes.append(True)
        session.closed = True
        session.close_receipt = receipt
        raise DebuggerShutdownError(receipt)

    def prepare(*args):
        return {}, 0, None, {}

    def single(*args):
        dispatched.append(True)
        raise original

    session.close = close
    monkeypatch.setattr(debug_dos_step, 'request_deadline', lambda *args: 1e18)
    monkeypatch.setattr(debug_dos_step, 'deadline_scope', lambda *args, **kwargs: nullcontext())
    monkeypatch.setattr(debug_dos_step, '_trace_idle', lambda d: None)
    monkeypatch.setattr(debug_dos_step, '_prepare', prepare)
    monkeypatch.setattr(debug_dos_step, '_single', single)

    with pytest.raises(RuntimeError) as raised:
        debug_dos_step.dos_step(session, 1, 300, 'into')
    assert raised.value is original
    assert session.close_receipt is receipt
    assert dispatched == [True] and closes == [True]


def test_uncertain_pause_settles_before_close(monkeypatch):
    from types import SimpleNamespace
    from fdisbull import debug_dos_step

    class FakeRPC:
        reader = object()
        writer = object()

    original = RuntimeError('lost pause reply')
    receipt = {'closed': True, 'status': 'closed', 'state': 'exited'}
    calls, closes = [], []
    status_polls = iter([
        {'session_id': 'session-1', 'state_revision': 1, 'state': 'running'},
        {'session_id': 'session-1', 'state_revision': 2, 'state': 'stopped',
         'last_stop': {'kind': 'pause'}},
    ])
    waits = 0
    session = SimpleNamespace(closed=False, metadata={'backend': 'dosbox'},
                               rpc=FakeRPC(), run_id='run', session_id='session-1',
                               _hooks=None, _layers=None, close_receipt=None)

    def call(method, params=None):
        nonlocal waits
        calls.append(method)
        if method == 'execution.continue':
            return {'session_id': 'session-1', 'state_revision': 1,
                    'operation_id': 'continue-1', 'state': 'running'}
        if method == 'execution.wait':
            if waits == 0:
                waits += 1
                return {'session_id': 'session-1', 'state_revision': 1, 'running': True}
            raise debug_dos_step.RpcAdmissionTimeout('wait budget exhausted')
        if method == 'session.status':
            if 'execution.pause' not in calls:
                return {'session_id': 'session-1', 'state_revision': 1,
                        'state': 'running', 'last_stop': {'kind': 'startup'}}
            return next(status_polls)
        if method == 'execution.pause':
            raise original
        raise AssertionError(method)

    def close():
        closes.append(True)
        session.closed = True
        session.close_receipt = receipt

    def prepare(*args):
        return {}, 1, SimpleNamespace(code=debug_dos_step.ix.Code.CALL_REL16), {}

    def over(d, before, revision, ins, points):
        return debug_dos_step._wait(d, revision)

    session.call = call
    session.close = close
    monkeypatch.setattr('fdisbull.dosbox_rpc.DOSBoxRPC', FakeRPC)
    monkeypatch.setattr(debug_dos_step, 'request_deadline', lambda *args: 1e18)
    monkeypatch.setattr(debug_dos_step, '_trace_idle', lambda d: None)
    monkeypatch.setattr(debug_dos_step, '_prepare', prepare)
    monkeypatch.setattr(debug_dos_step, '_over', over)

    with pytest.raises(RuntimeError) as raised:
        debug_dos_step.dos_step(session, 1, 300, 'over')
    assert raised.value is original
    assert session.close_receipt is receipt
    assert closes == [True]
    assert calls == ['execution.continue', 'execution.wait', 'execution.wait',
                      'session.status', 'execution.pause',
                      'session.status', 'session.status']


def test_debugger_error_first_status_read_bounded(monkeypatch):
    from threading import Lock
    from fdisbull import debug_dos_step as step, operation_budget as budget
    from fdisbull.dosbox_rpc import DebuggerError

    clock = SimpleNamespace(instant=60.0)
    clock.monotonic = lambda: clock.instant
    def tick(seconds):
        assert 0 <= seconds <= 0.05
        clock.instant += seconds
    clock.sleep = tick
    monkeypatch.setattr(step, 'time', clock)
    monkeypatch.setattr(budget, 'time', clock)

    class RPC:
        reader = writer = object()
        lock = Lock()
    rpc = RPC()
    session = SimpleNamespace(session_id='s', rpc=rpc, closed=False)
    reads, failed = [], False
    error = DebuggerError('lost pause reply')
    def call(method, params=None):
        nonlocal failed
        row = {'session_id': 's', 'state_revision': 2, 'state': 'running'}
        if method == 'execution.continue':
            clock.instant = 60.290
            return dict(row, operation_id='op')
        if method == 'execution.pause':
            failed = True
            raise error
        if method == 'session.status':
            if not failed:
                return row
            reads.append((clock.instant, session._rpc_deadline, session._rpc_timeout_cap_ms))
            clock.instant = session._rpc_deadline
            raise TimeoutError('bounded')
        raise AssertionError(method)
    session.call = call

    with budget.deadline_scope(session, 60.300, rpc_ms=15000,
                                admission_ms=5, cleanup_ms=3000):
        with pytest.raises(DebuggerError) as raised:
            step._wait(session, 2)
        assert raised.value is error
    assert len(reads) == 1
    start, end, cap = reads[0]
    assert start <= end <= 60.540001 and cap == 250


@pytest.mark.parametrize('fault, polls', [
    ('lost', 2), ('read-failed', 1), ('admission', 0),
    ('replaced-rpc', 0), ('changed-session', 0), ('closed-channel', 0),
])
def test_uncertain_continue_observes_its_own_stop_without_replaying(monkeypatch, fault, polls):
    from fdisbull import debug_dos_step as step, operation_budget as budget

    rpc = SimpleNamespace(reader=object(), writer=object())
    session = SimpleNamespace(session_id='s', rpc=rpc, closed=False)
    failure = (budget.RpcAdmissionTimeout('unsent') if fault == 'admission'
               else RuntimeError('lost continue reply'))
    calls, limits = [], []

    def call(method, params=None):
        calls.append(method)
        if method == 'execution.continue':
            if fault == 'replaced-rpc':
                session.rpc = SimpleNamespace(reader=object(), writer=object())
            elif fault == 'changed-session':
                session.session_id = 'other'
            elif fault == 'closed-channel':
                rpc.reader = None
            raise failure
        limits.append((session._rpc_deadline, session._rpc_timeout_cap_ms))
        if fault == 'read-failed':
            raise TimeoutError('readback failed')
        if len(limits) == 1:
            return {'session_id': 's', 'state': 'running', 'state_revision': 2}
        return {'session_id': 's', 'state': 'stopped', 'state_revision': 3,
                'last_stop': {'kind': 'breakpoint'}}

    session.call = call
    clock = SimpleNamespace(monotonic=lambda: 60.0, sleep=lambda delay: None)
    monkeypatch.setattr(step, 'time', clock)
    with budget.deadline_scope(session, 60.3, rpc_ms=15000, admission_ms=5, cleanup_ms=3000):
        with pytest.raises(type(failure)) as raised:
            step._wait(session, 2)
        assert raised.value is failure
        assert session._rpc_deadline == 60.3
    assert calls == ['execution.continue'] + ['session.status'] * polls
    assert limits == [(60.25, 250)] * polls
