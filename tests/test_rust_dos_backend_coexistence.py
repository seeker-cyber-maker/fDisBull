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


def test_default_dos_session_and_rust_session_are_distinct(monkeypatch):
    from fdisbull import rust_dos_backend, rust_dos_le
    project = SimpleNamespace(meta={'format': 'COM', 'filename': 'fixture.com'})
    def capture(name):
        return lambda *args, **kwargs: (name, kwargs)
    monkeypatch.setattr(debugger, 'DebugSession', capture('dosbox'))
    monkeypatch.setattr(rust_dos_backend, 'RustDOSSession', capture('rust-dos'))
    monkeypatch.setattr(rust_dos_le, 'RustDOSLESession', capture('rust-dos-le'))
    assert Project.debugger(project, 'app', 'scratch')[0] == 'dosbox'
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
