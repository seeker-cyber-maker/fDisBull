"""Run the real screenshot, frame-step and artifact paths over a host raster peer."""
from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace

import pytest

from fdisbull.debug_script import execute_script, validate_script
from fdisbull.qemu_dos_process import QemuDOSProcessSession
from fdisbull.screenshot_hooks import ScreenshotHookError
from test_qemu_screenshot_hooks import capture_owner, com_project, policy
from test_qemu_frame_step import source_step
from test_qemu_video_control import control, stopped
from test_qemu_video_frame import audio, observation, video


def script(*steps):
    return dict(format='fdisbull-script-1', backend='qemu-dos', steps=list(steps))


@pytest.fixture
def raster(source_step, capture_owner):
    """Use the COM project/layers from one peer and the native wire from another."""
    o, dos = source_step, capture_owner.session
    session = o.session
    original = type(session), session.project, session.run_id, session.version, session.metadata
    session.__class__ = QemuDOSProcessSession
    for field in ('project', 'run_id', 'metadata', 'version', '_runtime_epoch', '_process', '_deadline',
                  'layers', 'layer_enable', 'memory', '_layer_positions', '_layer_ram_applied'):
        setattr(session, field, getattr(dos, field))
    session.capabilities.update(code_layers=True)
    try:
        yield SimpleNamespace(session=session, peer=o, project=dos.project,
                              active=dos.active[:], effects=dos.effects, first=capture_owner.a)
    finally:
        session.__class__, session.project, session.run_id, session.version, session.metadata = original


def configured(o, **kwargs):
    return o.session.screenshot_hooks(policy(suspend_layers=[o.first], **kwargs))


def test_two_explicit_advances_retain_new_pixels_and_restore_stack(raster):
    o = raster
    session = o.session
    started = session.video_frame_start()
    configured(o, pre=[dict(op='assert', value=True, equals=True)], post=[dict(op='registers')])
    result = session.screenshot('prepared.png', advance_source_frames=2)
    report, meta = result['screenshot_hooks'], result['metadata']
    assert report['ok'] and report['post']['ok'] and report['restore'] == dict(ok=True, active=o.active)
    assert o.effects == [o.active[:1], o.active]
    progress = report['source_preparation']
    assert progress == meta['screenshot_hooks']['source_preparation']
    assert [r['frame_identity']['frame_id'] for r in progress['completed']] == [1, 2]
    assert progress['before']['stream'] == started['stream'] == meta['frame_identity']['stream']
    assert progress['completed'][-1]['first_sample_ns'] > progress['before']['observed_ns']
    for sample in progress['completed']:
        assert sample['raster_mode'] == {k: meta[k] for k in ('frame_profile', 'mode_id', 'width', 'height')}
    assert meta['frame_id'] == 2 and meta['completed_source_raster'] is True
    assert meta['pixel_sha256'] == sha256(o.peer.wire.rgb).hexdigest()
    assert meta['completed_guest_frame'] is None and meta['application_frame_complete'] is None
    assert meta['atomic'] is False and meta['legacy_phase_equivalence'] is None
    assert all(r['stop_on_hook'] for r in o.peer.executions) and len(o.peer.executions) == 2
    assert all(c != 'screendump' for c, _ in o.peer.wire.calls)
    assert session._qemu_surface_hook_evidence is None


@pytest.mark.parametrize('value', [True, False, -1, 0, 1, 129, 2.0, '2', '$n', [2]])
def test_invalid_source_count_rejects_whole_plan_before_an_earlier_layer_change(raster, value):
    o = raster
    steps = script(dict(op='layer-stack', active=[]), dict(op='screenshot', advance_source_frames=value))
    with pytest.raises(ValueError, match='advance_source_frames'):
        validate_script(steps)
    with pytest.raises(ValueError, match='advance_source_frames'):
        execute_script(o.session, steps)
    assert not o.effects and not o.peer.executions and not o.peer.wire.calls


@pytest.mark.parametrize('case', ['stream', 'capability', 'input', 'lease', 'schedule', 'bypass'])
def test_source_admission_leaves_caller_controls_alone(raster, case):
    o = raster
    configured(o)
    if case != 'stream':
        o.session.video_frame_start()
    if case == 'capability':
        o.session.capabilities['frame_step'] = False
    state = o.session._input_storage()
    if case == 'input':
        state['pending'].append(dict(key='a'))
    if case == 'lease':
        state['leases']['owned'] = dict(key='b')
    if case == 'schedule':
        state['schedule'] = dict(bound=True)
    before = deepcopy(state)
    with pytest.raises(ValueError, match='stream|stepping|input|hooks=True'):
        o.session.screenshot(advance_source_frames=2, hooks=case != 'bypass')
    assert not o.effects and not o.peer.executions and state == before
    assert not o.peer.vm.closed


def test_script_selects_a_fresh_source_with_no_stored_policy_and_no_hidden_followup(raster):
    o = raster
    o.session.video_frame_start()
    steps = script(dict(op='screenshot', name='three.png', advance_source_frames=3))
    assert validate_script(steps) == steps['steps']
    result = execute_script(o.session, steps)
    assert result['ok'], result
    proof = result['steps'][0]['result']['screenshot_hooks']
    assert proof['policy'] is None and len(proof['source_preparation']['completed']) == 3
    assert not o.session.screenshot_hooks()['configured']
    assert len(o.peer.executions) == 3
    # A direct retained read cannot execute another advance or acquire hook provenance.
    retained = o.session.capture_video_frame()
    assert retained['metadata']['frame_id'] == 3 and 'screenshot_hooks' not in retained['metadata']
    assert len(o.peer.executions) == 3


@pytest.mark.parametrize('at', [1, 2])
def test_first_non_frame_stop_keeps_prefix_and_restores_without_execution(raster, at):
    o = raster
    o.session.video_frame_start()
    configured(o, post=[dict(op='assert', value='done', equals='done')])

    def dispatch():
        if len(o.peer.executions) == at:
            o.peer.actual = stopped('breakpoint', reply='T05')
            o.peer.wire.accept(consumed=False)
        else:
            o.peer.wire.accept()

    o.peer.dispatch = dispatch
    with pytest.raises(ScreenshotHookError) as raised:
        o.session.screenshot('unreachable.png', advance_source_frames=3)
    report = raised.value.result
    assert not report['ok'] and report['capture'] is None
    prefix = report['source_preparation']
    assert len(prefix['completed']) == at - 1
    assert prefix['interrupted']['native_advance']['native_result']['outcome'] == 'breakpoint'
    assert prefix['last_stop']['breakpoint_ids'] == [17]
    assert len(o.peer.executions) == at and report['post']['ok']
    assert report['restore'] == dict(ok=True, active=o.active)
    assert o.effects == [o.active[:1], o.active]


def test_pre_failure_never_executes_and_post_failure_retains_published_capture(raster):
    o = raster
    o.session.video_frame_start()
    fail = [dict(op='assert', value='first', equals='second')]
    configured(o, pre=fail)
    with pytest.raises(ScreenshotHookError) as stopped_pre:
        o.session.screenshot(advance_source_frames=2)
    assert stopped_pre.value.result['capture'] is None and not o.peer.executions
    configured(o, post=fail)
    with pytest.raises(ScreenshotHookError) as stopped_post:
        o.session.screenshot(advance_source_frames=2)
    report = stopped_post.value.result
    assert report['errors'][0]['phase'] == 'post' and len(o.peer.executions) == 2
    assert report['capture']['metadata']['frame_id'] == 2
    assert report['restore']['active'] == o.active


@pytest.mark.parametrize('field', ['stream', 'mode', 'sample', 'retained-pixels', 'scanout',
                                   'layout', 'profile', 'width', 'height', 'mode-id'])
def test_source_identity_and_sampling_must_survive_until_publication(raster, field):
    o = raster
    o.session.video_frame_start()
    configured(o)
    step = o.session.frame_step

    def replaced(**kwargs):
        result = step(**kwargs)
        if len(o.peer.executions) == 2:
            if field == 'stream':
                result['frame_identity']['stream'] = 'other'
            elif field == 'mode':
                result['frame_identity']['configuration_generation'] += 1
            elif field == 'sample':
                result['native_advance']['frame']['first-sample-ns'] = 0
            elif field == 'scanout':
                result['native_advance']['frame']['scanout-layout'] = 'vga-mode12'
            elif field == 'layout':
                result['scanout_layout'] = 'vbe-banked-101'
            elif field == 'profile':
                result['frame_profile'] = 'different'
            elif field in ('width', 'height'):
                result[field] += 1
            elif field == 'mode-id':
                result['mode_id'] += 1
            else:
                result['native_advance']['frame']['pixel-sha256'] = '00' * 32
        return result

    o.session.frame_step = replaced
    with pytest.raises(ScreenshotHookError) as failure:
        o.session.screenshot(advance_source_frames=2)
    assert failure.value.result['capture'] is None and len(o.peer.executions) == 2
    assert not o.project.db.execute('SELECT count(*) FROM debug_artifacts').fetchone()[0]


@pytest.mark.parametrize('change', ['width', 'profile', 'layout', 'native-type'])
def test_publication_rejects_a_different_scanout_even_after_valid_steps(raster, change, monkeypatch):
    from fdisbull import qemu_screenshot_source as source

    o = raster
    o.session.video_frame_start()
    configured(o)
    bind = source.bind_source

    def changed(metadata, evidence):
        if change == 'width':
            metadata['width'] += 1
            metadata['frame']['width'] += 1
        elif change == 'native-type':
            metadata['frame']['height'] = float(metadata['height'])
        elif change == 'profile':
            metadata['frame_profile'] = 'different'
        else:
            metadata['scanout_layout'] = metadata['frame']['scanout-layout'] = 'vga-mode12'
        bind(metadata, evidence)

    monkeypatch.setattr(source, 'bind_source', changed)
    with pytest.raises(ScreenshotHookError) as raised:
        o.session.screenshot(advance_source_frames=2)
    assert len(o.peer.executions) == 2 and raised.value.result['capture'] is None
    # The video publisher closes the original owner for uncertain output.
    # Do not report an unobserved layer restore or dispatch more guest work.
    assert raised.value.result['restore'] == dict(ok=False)
    assert o.session.closed or o.peer.vm.closed
    assert o.session.vm._fdisbull_control_quarantine
    assert not o.project.db.execute('SELECT count(*) FROM debug_artifacts').fetchone()[0]


def test_reconfiguration_during_step_stops_before_second_frame_and_preserves_original(raster):
    o = raster
    o.session.video_frame_start()
    saved = configured(o)

    def change():
        o.peer.wire.accept()
        o.project.debug_screenshot_hooks(policy())

    o.peer.dispatch = change
    with pytest.raises(ScreenshotHookError) as raised:
        o.session.screenshot(advance_source_frames=2)
    report = raised.value.result
    assert report['policy'] == saved['id'] and 'policy changed' in report['errors'][0]['message']
    assert report['capture'] is None and report['restore']['active'] == o.active
    assert len(o.peer.executions) == 1


def test_grid_json_retains_raw_identity_and_nested_source_evidence(raster, tmp_path, monkeypatch):
    from fdisbull.cli import respond
    from fdisbull.debugger import DebugWorkspace
    from fdisbull.output_limits import OutputPolicy, output_policy_context

    o = raster
    configured(o)
    o.session.video_frame_start()
    workspace = DebugWorkspace()
    workspace.sessions[o.session.run_id] = o.session
    monkeypatch.setattr('time.monotonic_ns', lambda: 100_000_000_000)
    params = dict(project=str(o.project.path), run=o.session.run_id, advance_source_frames=2, grid=True)
    with output_policy_context(OutputPolicy(1024 * 1024, artifact_dir=tmp_path / 'outputs')):
        reply = respond(dict(id=2, method='debug-screenshot', params=params), debugger=workspace)
    assert reply['ok'], reply
    image = reply['result']
    assert image['metadata']['frame_id'] == 2 and len(o.peer.executions) == 2
    grid = image['metadata']['coordinate_grid']
    raw, derived = o.project.debug_artifacts(run=o.session.run_id)['artifacts']
    assert raw['kind'] == 'screenshot' and derived['kind'] == 'screenshot-grid'
    assert grid['source_artifact'] == raw['id'] and grid['source_sha256'] == raw['sha256']
    for k in ('screenshot_hooks', 'frame_identity', 'pixel_sha256', 'captured_ns'):
        assert derived['metadata'][k] == raw['metadata'][k]
    assert image['screenshot_hooks']['restore']['active'] == o.active


def test_source_macro_refusal_precedes_execution(raster):
    from fdisbull.qemu_macros import _literal_preflight
    with pytest.raises(ValueError, match='Macro screenshots'):
        _literal_preflight(raster.session, dict(op='screenshot', advance_source_frames=2))
    assert not raster.peer.wire.calls and not raster.effects and not raster.peer.executions


def test_owner_deadline_cannot_start_a_second_raster_or_a_cleanup_run(raster, monkeypatch):
    import time
    o = raster
    configured(o)
    o.session.video_frame_start()
    now = time.monotonic()
    outer = now + 0.5
    o.session._rpc_deadline = outer
    frame_step = o.session.frame_step
    calls = []

    def late(**kwargs):
        calls.append(kwargs)
        result = frame_step(**kwargs)
        monkeypatch.setattr('time.monotonic', lambda: outer + 0.1)
        return result

    o.session.frame_step = late
    with pytest.raises(ScreenshotHookError) as raised:
        o.session.screenshot(advance_source_frames=2)
    report = raised.value.result
    assert report['capture'] is None and report['errors'][0]['type'] == 'TimeoutError'
    assert report['source_preparation']['unverified_step']['frame_id'] == 1
    assert report['source_preparation']['completed'] == []
    assert report['restore'] == dict(ok=False) and o.session.vm._fdisbull_control_quarantine
    assert len(calls) == len(o.peer.executions) == 1 and 1 <= calls[0]['timeout_ms'] <= 500
    assert o.session.closed or o.peer.vm.closed


def test_interrupted_script_keeps_failed_result_and_cancels_the_suffix(raster):
    o = raster
    configured(o)
    o.session.video_frame_start()
    o.peer.actual = stopped('breakpoint', reply='T05')
    o.peer.dispatch = lambda: o.peer.wire.accept(consumed=False)
    plan = script(dict(op='screenshot', advance_source_frames=2), dict(op='layer-stack', active=[]))
    result = execute_script(o.session, plan)
    assert not result['ok'] and len(result['steps']) == 1
    report = result['steps'][0]['result']
    assert not report['ok'] and report['capture'] is None and report['restore']['ok']
    assert report['source_preparation']['last_stop']['breakpoint_ids'] == [17]
    assert o.session.layers()['active'] == o.active and len(o.peer.executions) == 1


def test_agent_discovery_distinguishes_passive_and_explicit_source_capture():
    from pathlib import Path
    import json
    from fdisbull.cli import METHODS
    from fdisbull.dos_migration import migration_status

    root = Path(__file__).resolve().parents[1]
    assert 'advance_source_frames' in METHODS['debug-screenshot']
    for surface in ('debug-screenshot', 'debug-screenshot-hooks'):
        row, = migration_status(surface=surface)['public_methods']
        assert 'advance_source_frames' in row['native_route'] and row['qualification'] == 'unqualified'
    plan = json.loads((root / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    for entry in plan['work_groups']:
        if entry['id'] in ('screenshot-hooks', 'coherent-frames'):
            for kind in ('host', 'paired', 'cold'):
                name = 'screenshot-source-' + kind
                assert name in entry['existing_test_sets']
                args = plan['test_sets'][name]['argv']
                assert all((root / p).is_file() for p in args if p.startswith('tests/'))
    cold = next(item for item in plan['required_campaigns'] if item['id'] == 'cold-restore-and-epoch')
    assert 'screenshot-source-cold' in cold['existing_test_sets'] and cold['qualification'] == 'unqualified'


def test_stale_unconfigured_stack_cannot_publish_or_run_cleanup(raster):
    o = raster
    o.session.video_frame_start()

    def unplanned_change():
        o.peer.wire.accept()
        o.session.layers([])

    o.peer.dispatch = unplanned_change
    with pytest.raises(ScreenshotHookError) as raised:
        o.session.screenshot(advance_source_frames=2)
    report = raised.value.result
    assert report['capture'] is None and report['restore'] == dict(ok=False)
    assert report['source_preparation']['unverified_step']['frame_id'] == 1
    assert o.session.vm._fdisbull_control_quarantine and len(o.peer.executions) == 1
    assert o.session.closed or o.peer.vm.closed


@pytest.mark.parametrize('failure', ['pre', 'post', 'breakpoint'])
def test_json_capture_failure_distinguishes_no_frame_from_stored_image(raster, tmp_path, failure):
    import json
    from fdisbull.cli import respond
    from fdisbull.debugger import DebugWorkspace
    from fdisbull.output_limits import OutputPolicy, output_policy_context

    o = raster
    o.session.video_frame_start()
    fail = [dict(op='assert', value='first', equals='second')]
    configured(o, **({failure: fail} if failure != 'breakpoint' else {}))
    if failure == 'breakpoint':
        def interrupt():
            o.peer.actual = stopped('breakpoint', reply='T05')
            o.peer.wire.accept(consumed=False)
        o.peer.dispatch = interrupt

    workspace = DebugWorkspace()
    workspace.sessions[o.session.run_id] = o.session
    params = dict(project=str(o.project.path), run=o.session.run_id, advance_source_frames=2)
    try:
        with output_policy_context(OutputPolicy(1024 * 1024, artifact_dir=tmp_path / 'outputs')):
            reply = respond(dict(id=7, method='debug-screenshot', params=params), debugger=workspace)
    finally:
        workspace.sessions.clear()
    assert not reply['ok'] and reply['id'] == 7 and reply['error']['type'] == 'ScreenshotHookError'
    report = json.loads(json.dumps(reply, allow_nan=False))['error']['result']
    assert not report['ok'] and report['restore'] == dict(ok=True, active=o.active)
    assert len(o.peer.executions) == {'pre': 0, 'post': 2, 'breakpoint': 1}[failure]
    images = [row for row in o.project.debug_artifacts(run=o.session.run_id)['artifacts']
              if row['kind'] == 'screenshot']
    if failure == 'post':
        image, = images
        assert image['id'] == report['capture']['artifact']
        assert image['sha256'] == report['capture']['sha256']
        assert image['metadata']['frame_id'] == 2
    else:
        assert report['capture'] is None and not images
    if failure == 'breakpoint':
        assert report['source_preparation']['last_stop']['breakpoint_ids'] == [17]
    else:
        assert report['errors'][0]['phase'] == ('pre-or-capture' if failure == 'pre' else 'post')
        assert report[failure]['ok'] is False


@pytest.mark.parametrize('fault', ['late', 'before-commit', 'lost-ack', 'terminal-failure', 'changed-run'])
def test_screenshot_terminal_event_preserves_one_capture_after_publication_failure(
        raster, monkeypatch, fault):
    import json
    import time
    from fdisbull.project import Project

    o = raster
    configured(o)
    o.session.video_frame_start()
    run = o.session.run_id
    deadline = time.monotonic() + 5
    monkeypatch.setattr(o.session, '_rpc_deadline', deadline, raising=False)
    event = o.session._event
    attempts = []

    def interrupted(operation, evidence):
        if operation == 'screenshot-hooks':
            attempts.append(evidence)
            if fault == 'before-commit':
                raise OSError('initial event unavailable')
            event(operation, evidence)
            if fault == 'late':
                # Only the final deadline check sees a late clock.
                monkeypatch.setattr('fdisbull.qemu_screenshot_hooks.time',
                                    SimpleNamespace(monotonic=lambda: deadline + 1))
                return
            if fault == 'changed-run':
                monkeypatch.setattr(o.session, 'run_id', 'foreign')
            raise OSError('initial acknowledgement lost')
        if operation == 'screenshot-hooks-terminal':
            assert o.session.run_id == run
            attempts.append(evidence)
            if fault == 'terminal-failure':
                raise OSError('terminal event unavailable')
        event(operation, evidence)

    monkeypatch.setattr(o.session, '_event', interrupted)
    with pytest.raises(ScreenshotHookError) as raised:
        o.session.screenshot('single.png', advance_source_frames=2)
    report = raised.value.result
    assert not report['ok'] and report['restore'] == dict(ok=True, active=o.active)
    assert [e['phase'] for e in report['errors']] == ['completion' if fault == 'late' else 'evidence']
    assert report['errors'][0]['type'] == ('TimeoutError' if fault == 'late' else 'OSError')
    assert attempts[0]['ok'] and not attempts[0]['errors'] and 'terminal' not in attempts[0]
    assert len(attempts) == (1 if fault == 'changed-run' else 2)
    terminal = report['terminal']
    assert terminal['supersedes'] == 'screenshot-hooks' and terminal['retry_safe'] is False
    assert terminal['original_event'] == ('acknowledged' if fault == 'late' else 'unconfirmed')
    assert len(o.peer.executions) == 2 and o.effects == [o.active[:1], o.active]
    assert not o.session.closed and o.session._qemu_surface_hook_evidence is None
    with Project(o.project.path) as reopened:
        rows = [e for e in reopened.debug_events(run)['events'] if e['operation'].startswith('screenshot-hooks')]
        if fault != 'before-commit':
            original = rows.pop(0)
            assert original['operation'] == 'screenshot-hooks'
            assert original['evidence'] == json.loads(json.dumps(attempts[0]))
            assert original['evidence']['attempt'] == report['attempt']
        if fault in ('terminal-failure', 'changed-run'):
            assert not rows
            assert terminal['publication_error'] == ('OSError' if fault == 'terminal-failure' else 'ValueError')
        else:
            final, = rows
            assert final['operation'] == 'screenshot-hooks-terminal'
            assert final['evidence'] == json.loads(json.dumps(report))
            assert 'publication_error' not in terminal
        image, = [a for a in reopened.debug_artifacts(run=run)['artifacts'] if a['kind'] == 'screenshot']
        assert image['id'] == report['capture']['artifact']
        assert image['metadata']['screenshot_hooks']['attempt'] == report['attempt']
        assert image['metadata']['frame_id'] == 2


def test_screenshot_error_4096_byte_reply_exports_original_failure_without_replay(raster, tmp_path):
    import json
    from fdisbull.cli import respond
    from fdisbull.debugger import DebugWorkspace
    from fdisbull.output_limits import OutputPolicy, output_policy_context

    o = raster
    o.session.video_frame_start()
    configured(o, post=[dict(op='assert', value='x' * 5000, equals='absent')])
    workspace = DebugWorkspace()
    run = o.session.run_id
    workspace.sessions[run] = o.session
    request = dict(id=42, method='debug-screenshot', params=dict(
        project=str(o.project.path), run=run, name='committed.png', advance_source_frames=2))
    policy = OutputPolicy(4096, artifact_dir=tmp_path / 'outputs')
    try:
        with output_policy_context(policy):
            reply = respond(request, debugger=workspace)
            assert not reply['ok'] and reply['id'] == 42 and reply['error']['type'] == 'ScreenshotHookError'
            assert len(policy.render(reply).encode('ascii')) + 1 <= 4096
            marker = reply['output']
            assert marker['status'] == 'artifact_required' and marker['complete'] is False
            assert marker['retry_safe'] is False and marker['execution']['ok'] is False
            stored = marker['artifact']
            assert stored['bytes'] > 4096
            before = o.project.debug_events(run)['events']
            path = tmp_path / 'failure.json'
            exported = respond(dict(method='output-export', params=dict(
                artifact=stored['id'], output=str(path))))
            assert exported['ok'] and not policy.delivery_failed
    finally:
        workspace.sessions.clear()
    data = path.read_bytes()
    assert len(data) == stored['bytes'] and sha256(data).hexdigest() == stored['sha256']
    recovered = json.loads(data)
    assert not recovered['ok'] and recovered['id'] == 42
    assert recovered['error']['type'] == 'ScreenshotHookError'
    report = recovered['error']['result']
    assert not report['ok'] and report['errors'][0]['phase'] == 'post'
    assert report['restore'] == dict(ok=True, active=o.active)
    assert o.project.debug_events(run)['events'] == before and len(o.peer.executions) == 2
    attempt, = [e['evidence'] for e in before if e['operation'] == 'screenshot-hooks']
    assert attempt['attempt'] == report['attempt'] and not attempt['ok']
    image, = [a for a in o.project.debug_artifacts(run=run)['artifacts'] if a['kind'] == 'screenshot']
    assert image['id'] == report['capture']['artifact'] == attempt['capture']['artifact']
    assert image['sha256'] == report['capture']['sha256']
