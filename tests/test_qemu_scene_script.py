"""Real scripts, privately retained reports and authored native boundaries."""
import json
import pytest

from test_qemu_dos_source_admission import owned
from test_qemu_runtime_memory import ram, ADDRESS
from test_qemu_movement import moving
from test_qemu_scene_act import acting, script, arm_count, request
from test_qemu_text import room
from test_qemu_scene_interaction import frame
from test_qemu_spatial_actions import physical, host_plan


def steps(root, workflow, projection, route):
    locator = dict(resource_root=str(root))
    if route == 'text':
        locator['projection'] = projection['id']
        return [dict(op='text-observe', **locator, **{'as': 'view'}),
                dict(op='text-act', **locator, request=dict(verb='step', item=None,
                    target='$view.objects.0.id', context_token='$view.context.token'))]
    locator.update(workflow=workflow['id'], action='private-step')
    return [dict(op='workflow-observe', **locator, **{'as': 'view'}),
            dict(op='workflow-act', **locator, timeout_ms=6000)]


def saved(project, session, *route):
    info = project.debug_save_script('route.json', script(*route))
    report = session.script(script_id=info['script_id'])
    raw = project.db.execute('SELECT data FROM debug_artifacts WHERE id=?', (report['artifact'],)).fetchone()[0]
    assert json.loads(raw) == {k: v for k, v in report.items() if k != 'artifact'}
    return report


@pytest.mark.parametrize('route', ['text', 'workflow'])
@pytest.mark.parametrize('stop', [False, True])
def test_saved_projection_and_terminal_receipt(room, route, stop):
    o = room
    if stop: o.stop_on = 1
    plan = steps(o.root, o.workflow, o.projection, route)
    report = saved(o.project, o.session, *plan, dict(op='assert', value=1, equals=1))
    assert report['ok'] is not stop, report['error']
    assert report['completed_steps'] == (1 if stop else 3)
    assert arm_count(o) == len(o.runs) == 1
    first, last = o.project.debug_workflow_receipts('route')
    assert first['attempt'] == last['attempt']
    if stop:
        assert len(report['steps']) == 2 and report['input_cleanup'] is None
        assert last['scene_action']['status'] == 'stopped'
        assert o.session.input_state()['leases'] and not o.closed
        assert len(o.reads) == o.reads_at_stop
    else:
        assert last['result']['effect']['matched']
    if route == 'text':
        assert 'private-step' not in json.dumps(report['steps'])


@pytest.mark.parametrize('stop', [False, True])
def test_saved_navigation_and_click(frame, stop):
    o = frame
    if stop: o.stop_on = 1
    click = dict(o.args, op='scene-click', scene=o.saved['id'])
    report = saved(o.project, o.session, dict(op='scene-navigation', scene=o.saved['id'], point=[4, 4]),
                   click, dict(op='assert', value=True, equals=True))
    assert report['steps'][0]['result']['classification'] == 'blocked'
    assert report['ok'] is not stop, report['error']
    assert report['steps'][1]['result']['status'] == ('stopped' if stop else 'matched')
    if stop:
        assert len(o.runs) == len(o.deliveries) == 1 and report['input_cleanup'] is None


@pytest.mark.parametrize('route', ['spatial-action', 'assisted-travel'])
def test_saved_spatial_first_stop(acting, route):
    o = acting
    o.stop_on = 1
    if route == 'assisted-travel':
        o.session.spatial_policy('assisted')
        args = dict(plan=host_plan(o))
    else:
        args = physical(o)
    report = saved(o.project, o.session, dict(op=route, **args), dict(op='assert', value=1, equals=1))
    assert not report['ok'] and report['completed_steps'] == 0
    result = report['steps'][0]['result']
    assert result['status'] == 'stopped' and result['stop']['outcome'] == 'breakpoint', result
    assert len(o.runs) == 1 and len(report['steps']) == 1


def canary():
    return dict(op='write-memory', address=ADDRESS + 2, data_hex='09', expected_hex='00')


@pytest.mark.parametrize('change', ['shape', 'verb', 'target', 'index', 'item', 'token', 'alias', 'root',
                                    'projection', 'inventory', 'held', 'timeout', 'dependency', 'unknown'])
def test_text_workflow_preflight_blocks_prior_effect(room, change):
    o = room
    plan = steps(o.root, o.workflow, o.projection, 'text')
    view, submit = plan
    cmd = submit['request']
    if change == 'shape': cmd['args'] = {}
    if change == 'verb': cmd['verb'] = 'teleport'
    if change == 'target': cmd['target'] = '$view.inventory.-1.id'
    if change == 'index': cmd['target'] = '$view.objects.42.id'
    if change == 'item': cmd['item'] = '$other.objects.0.id'
    if change == 'token': cmd['context_token'] = 'old'
    if change == 'alias': plan.insert(1, dict(op='assert', value=1, equals=1, **{'as': 'view'}))
    if change == 'root': submit['resource_root'] += '/other'
    if change == 'projection': submit['projection'] = 'words'
    if change == 'inventory': (o.root / 'witness').write_bytes(b'new')
    if change == 'held': o.session.vm._frame_key_owner = 'foreign'
    if change in ('timeout', 'dependency', 'unknown'):
        plan = steps(o.root, o.workflow, o.projection, 'workflow')
        if change == 'timeout': plan[-1]['timeout_ms'] = True
        if change == 'unknown': plan[-1]['action'] = 'missing'
        if change == 'dependency':
            doc = o.workflow['definition']
            doc['actions'][0]['dependencies'][0]['status'] = 'unknown'
            blocked = o.project.debug_save_workflow('blocked', doc, resource_root=o.root)
            plan[-1]['workflow'] = blocked['id']
    with pytest.raises(ValueError):
        o.session.script(script(canary(), *plan))
    assert not o.writes and not o.runs and not arm_count(o)


@pytest.mark.parametrize('change', ['mode', 'frame', 'session', 'delivery', 'object', 'point', 'footprint'])
def test_frame_preflight_refuses_before_canary(frame, change):
    o = frame
    click = dict(o.args, scene=o.saved['id'], op='scene-click')
    nav = dict(op='scene-navigation', scene=o.saved['id'], point=[4, 4])
    if change == 'mode': click['mode_id'] += 1
    if change == 'frame': click['frame_id'] += 1
    if change == 'session': click['session_id'] = '2' * 32
    if change == 'delivery': click['delivery'] = 'automatic'
    if change == 'object': click['object'] = 'other'
    if change == 'point': nav['point'] = [8, 8]
    if change == 'footprint': nav['footprint'] = dict(width=2, height=2, anchor=[3, 3])
    with pytest.raises(ValueError):
        o.session.script(script(canary(), nav, click))
    assert not o.runs and not o.deliveries and not o.writes


@pytest.mark.parametrize('change', ['frame-scene', 'fair', 'multiple', 'policy', 'map', 'input', 'version', 'bool'])
def test_spatial_preflight_refuses_before_canary(acting, change):
    o = acting
    if change in ('frame-scene', 'fair', 'multiple', 'policy'):
        o.session.spatial_policy('assisted')
        plan = host_plan(o)
        action = dict(op='assisted-travel', plan=plan)
        if change == 'frame-scene':
            from test_scene_domain_integration import scene
            plan['scene_revision'] = o.project.debug_save_scene('legacy', scene(o.project))['id']
        if change == 'fair': o.session.spatial_policy('physical', fair_play=True)
        if change == 'multiple': plan['writes'] *= 2
        if change == 'policy': action['timeout_ms'] = '$bound.value'
    else:
        action = dict(op='spatial-action', **physical(o))
        if change == 'map': action['map_revision'] = 'f' * 32
        if change == 'input': action['definition']['inputs'][0]['key'] = 'b'
        if change == 'version': action['definition']['version'] = True
        if change == 'bool': action['timeout_ms'] = True
    with pytest.raises(ValueError):
        o.session.script(script(canary(), action))
    assert not o.writes and not o.runs and not arm_count(o)


def test_stale_token_and_unsatisfied_observation_are_terminal(room):
    o = room
    view, act = steps(o.root, o.workflow, o.projection, 'text')
    report = saved(o.project, o.session, view, dict(op='spatial-policy', mode='physical', fair_play=True),
                   act, canary())
    assert report['completed_steps'] == 2 and not report['ok']
    assert report['steps'][-1]['result']['status'] == 'rejected'
    o.ram[2] = 1
    report = o.session.script(script(view, canary()))
    assert not report['ok'] and report['completed_steps'] == 0
    assert report['steps'][0]['result'] == {'complete': False}
    assert not o.runs and not arm_count(o) and not o.writes


def test_saved_text_public_round_trip(room):
    o = room
    plan = steps(o.root, o.workflow, o.projection, 'text')
    info = o.project.debug_save_script('text.json', script(*plan))
    reply = request(o, 'debug-script', script_id=info['script_id'])
    assert reply['ok'] and reply['result']['ok'], reply
    assert reply['result']['steps'][1]['result']['status'] == 'success'
    assert arm_count(o) == len(o.runs) == 1


@pytest.mark.parametrize('route', ['text', 'workflow'])
def test_report_failure_retains_attempt_and_quarantines(room, monkeypatch, route):
    o = room
    original = o.session._artifact
    def fail(name, kind, *args, **kwargs):
        if kind == 'script-result': raise OSError('authored script publication failure')
        return original(name, kind, *args, **kwargs)
    monkeypatch.setattr(o.session, '_artifact', fail)
    plan = steps(o.root, o.workflow, o.projection, route)
    reply = request(o, 'debug-script', script=script(*plan))
    assert not reply['ok'] and reply['error']['type'] == 'OSError'
    assert reply['error']['script_result']['completed_steps'] == 2
    assert len(o.project.debug_workflow_receipts('route')) == 2
    assert arm_count(o) == len(o.runs) == 1 and o.closed


def test_click_macro_keeps_previous_primitive_boundary(frame):
    from test_qemu_macros import define
    o = frame
    click = dict(o.args, scene=o.saved['id'], op='scene-click')
    macro = define(o, [click])
    with pytest.raises(ValueError, match='Unsupported QEMU macro primitives'):
        o.session.macro(macro, 'action')
    assert not o.runs and not o.deliveries


def test_declared_policy_transition_precedes_assisted_travel(acting):
    o = acting
    o.session.spatial_policy('physical', fair_play=True)
    with pytest.raises(ValueError):
        o.session.script(script(canary(), dict(op='spatial-policy', mode='assisted'),
                                dict(op='assisted-travel', plan=host_plan(o))))
    assert not o.runs and not o.writes


def test_text_inherits_script_deadline_and_late_publication_is_terminal(room, monkeypatch):
    import time
    o = room
    clock = [time.monotonic()]
    monkeypatch.setattr(time, 'monotonic', lambda: clock[0])
    before = clock[0]
    expected = before + 5
    owner = o.session
    original = owner._artifact
    advance = owner._clock_advance_with_hooks
    def bounded(delta, **kwargs):
        assert owner.vm.operation_deadline == owner._rpc_deadline <= expected
        assert owner.vm.qmp.operation_deadline <= expected
        return advance(delta, **kwargs)
    def late(name, kind, *args, **kwargs):
        value = original(name, kind, *args, **kwargs)
        if kind == 'script-result': clock[0] += 6
        return value
    monkeypatch.setattr(owner, '_clock_advance_with_hooks', bounded)
    monkeypatch.setattr(owner, '_artifact', late)
    plan = steps(o.root, o.workflow, o.projection, 'text')
    reply = request(o, 'debug-script', script=script(*plan), timeout_ms=5000)
    assert not reply['ok'] and reply['error']['type'] == 'TimeoutError', reply
    report = reply['error']['script_result']
    assert report['completed_steps'] == 2 and report['artifact']
    assert arm_count(o) == len(o.runs) == 1 and o.closed


@pytest.mark.parametrize('op', ['assisted-travel', 'spatial-action'])
@pytest.mark.parametrize('block_report', [False, True])
def test_spatial_publication_failure_keeps_stop_and_effect(acting, monkeypatch, op, block_report):
    o, session = acting, acting.session
    o.stop_on = 1
    if op == 'assisted-travel':
        session.spatial_policy('assisted')
        args = dict(plan=host_plan(o))
    else:
        args = physical(o)
    event, artifact = session._event, session._artifact
    error = OSError('authored event publication failure')
    if block_report:
        error.result = dict(boundary='original')
    def fail_event(kind, payload):
        if kind == op:
            raise error
        return event(kind, payload)
    def fail_report(name, kind, *args, **kwargs):
        if block_report and kind == 'script-result':
            raise OSError('authored script report failure')
        return artifact(name, kind, *args, **kwargs)
    monkeypatch.setattr(session, '_event', fail_event)
    monkeypatch.setattr(session, '_artifact', fail_report)
    route = script(dict(op=op, **args), canary())
    if block_report:
        with pytest.raises(OSError) as caught:
            session.script(route)
        assert caught.value is error and error.script_publication_error['type'] == 'OSError'
        report = error.script_result
        assert report['steps'][0]['result'] == dict(boundary='original')
        evidence = report['steps'][0]['spatial_result']
    else:
        report = session.script(route)
        evidence = report['steps'][0]['result']
        raw = o.project.db.execute('SELECT data FROM debug_artifacts WHERE id=?', (report['artifact'],)).fetchone()[0]
        assert json.loads(raw)['steps'][0]['result'] == evidence
    assert not report['ok'] and report['completed_steps'] == 0 and len(report['steps']) == 1
    assert evidence['status'] == 'stopped' and evidence['stop']['outcome'] == 'breakpoint'
    assert len(o.runs) == 1 and o.closed and session.vm._fdisbull_control_quarantine
    if op == 'assisted-travel':
        assert evidence['writes'][0]['verified'] and len(o.writes) == 1 and not arm_count(o)
    else:
        assert evidence['inputs'][0]['attempted'] and arm_count(o) == 1 and not o.writes


@pytest.mark.parametrize('stage', ['before', 'write', 'advance', 'event'])
def test_spatial_cancel_propagates_with_script_prefix(acting, monkeypatch, stage):
    o, session = acting, acting.session
    session.spatial_policy('assisted')
    cancel = KeyboardInterrupt('authored cancellation')
    original = session._event
    def interrupt(*args, **kwargs):
        raise cancel
    def event(name, value):
        if (stage == 'write' and name == 'runtime-memory-write'
                or stage == 'event' and name == 'assisted-travel'):
            raise cancel
        return original(name, value)
    monkeypatch.setattr(session, '_event', event)
    if stage == 'before':
        monkeypatch.setattr(session, 'scene_check', interrupt)
    if stage == 'advance':
        monkeypatch.setattr(session, '_clock_advance_with_hooks', interrupt)
    with pytest.raises(KeyboardInterrupt) as caught:
        session.script(script(dict(op='assisted-travel', plan=host_plan(o)), canary()))
    assert caught.value is cancel
    assert cancel.script_result['steps'][0]['result'] is cancel.spatial_result
    assert len(cancel.script_result['steps']) == 1 and not cancel.script_result['ok']
    if stage == 'before':
        assert not o.writes and not o.closed and not o.runs
    else:
        assert len(o.writes) == 1 and o.closed and session.vm._fdisbull_control_quarantine
        assert len(o.runs) == int(stage == 'event')
        if stage == 'write':
            assert cancel.spatial_result['failure']['dispatch_outcome'] == 'unknown'
        else:
            assert cancel.spatial_result['writes'][0]['verified']


@pytest.mark.parametrize('cause', ['ordinary', 'early', 'breakpoint', 'signal', 'hook_hits',
                                   'layer_conflict', 'save_boundary_conflict', 'standalone'])
def test_clock_stop_in_saved_scene_route(room, cause):
    o = room
    calls = []
    reason = dict(kind='stopped', breakpoint_ids=[], native_reply='T02thread:1;')
    receipt = dict(outcome='stopped', timed_out=False, clock_budget=dict(deadline_reached=cause != 'early'),
                   session=dict(state='stopped', stop_reason=reason))
    if cause in ('breakpoint', 'standalone'):
        reason['breakpoint_ids'] = [7]
    elif cause == 'signal':
        reason['native_reply'] = 'T05thread:1;'
    elif cause in ('hook_hits', 'layer_conflict', 'save_boundary_conflict'):
        receipt[cause] = ['conflict']

    def advance(delta_ns, *, timeout_ms):
        calls.append((delta_ns, timeout_ms))
        return receipt

    o.session.clock_advance = advance
    clock = dict(op='clock-advance', delta_ns=1000000, timeout_ms=500)
    if cause == 'standalone':
        # Standalone timing scripts keep their existing inspection semantics.
        report = saved(o.project, o.session, clock, dict(op='assert', value=1, equals=1))
        assert report['ok'] and report['steps'][0]['result'] == receipt
    else:
        observe, _ = steps(o.root, o.workflow, o.projection, 'text')
        report = saved(o.project, o.session, observe, clock, canary())
        assert report['steps'][1]['result'] == receipt
        if cause == 'ordinary':
            assert report['ok'] and len(o.writes) == 1
        else:
            assert not report['ok'] and report['error']['index'] == 1
            assert 'competing stop' in report['error']['message']
            assert len(report['steps']) == 2 and not o.writes and report['input_cleanup'] is None
    assert calls == [(1000000, 500)] and not o.runs and not arm_count(o)


@pytest.mark.parametrize('route', ['text', 'workflow'])
@pytest.mark.parametrize('interval', [None, 25, 1])
def test_pinned_interval_applies_to_workflow_script_preflight_and_dispatch(
        acting, tmp_path, monkeypatch, route, interval):
    from fdisbull import qemu_scene_act
    from test_qemu_scene_act import action_definition
    from test_qemu_text import author

    o = acting
    definition = action_definition()
    if interval is not None:
        definition['objects'][0]['workflow_slice_ms'] = interval
    scene = o.project.debug_save_scene('room', definition, parent=o.info['id'])
    root = tmp_path / 'resources'
    workflow, projection = author(o.project, root, scene)
    selected = o.project.debug_scene_info(scene['id'])['definition']['objects'][0]
    assert ('workflow_slice_ms' in selected) == (interval is not None)
    calls = []
    preflight = qemu_scene_act.preflight

    def observed(*args, **kwargs):
        calls.append(kwargs['slice_ms'])
        return preflight(*args, **kwargs)

    monkeypatch.setattr(qemu_scene_act, 'preflight', observed)
    result = saved(o.project, o.session, *steps(root, workflow, projection, route))
    assert result['ok'] and arm_count(o) == 1, result.get('error')
    first, last = o.project.debug_workflow_receipts('route')
    assert first['attempt'] == last['attempt']
    plan = last['result']['action_wait']['input_plan']
    expected = 10 if interval is None else interval
    assert len(calls) >= 2 and set(calls) == {expected}
    assert plan['requested_slice_ns'] == plan['poll_tail_ns'] == expected * 1_000_000
    assert plan['effective_first_slice_ns'] == (22 + expected) * 1_000_000
    assert not plan['replay']
    if route == 'text':
        assert 'workflow_slice_ms' not in json.dumps(result['steps'])


@pytest.mark.parametrize('invalid', [False, True, 0, -3, 78, 1001, 1.5, '20', '$wait', None])
def test_invalid_workflow_interval_does_not_create_a_scene_or_press(acting, invalid):
    from test_qemu_scenes import save
    from test_qemu_scene_act import action_definition
    o = acting
    doc = action_definition()
    doc['objects'][0]['workflow_slice_ms'] = invalid
    # The authored press is 22 ms and its guest allowance is 100 ms.
    with pytest.raises(ValueError, match='workflow_slice_ms|strictly inside'):
        save(o, doc, name='invalid-cadence')
    assert [row['name'] for row in o.project.debug_scenes()['scenes']] == ['room']
    assert not arm_count(o) and not o.runs


def test_direct_scene_interval_stays_independent_of_workflow_interval(acting):
    from test_qemu_scene_act import action_definition
    o = acting
    doc = action_definition()
    doc['objects'][0]['workflow_slice_ms'] = 25
    info = o.project.debug_save_scene('room', doc, parent=o.info['id'])
    result = o.session.scene_act(info['id'], 'actor', slice_ms=11)
    assert result['action_wait']['input_plan']['requested_slice_ns'] == 11_000_000
    assert arm_count(o) == 1


@pytest.mark.parametrize('route', ['text', 'workflow'])
@pytest.mark.parametrize('stop', [False, True])
def test_saved_positioned_workflow_click(frame, tmp_path, route, stop):
    from test_qemu_text import author

    o, s, root = frame, frame.session, tmp_path / 'inventory'
    wf, projection = author(o.project, root, o.saved, runtime=False)
    if stop:
        o.stop_on = 1
    plan = steps(root, wf, projection, route)
    report = saved(o.project, s, *plan, dict(op='assert', value=1, equals=1))
    assert report['ok'] is not stop, report['error']
    assert report['completed_steps'] == (1 if stop else 3)
    assert len(o.deliveries) == (1 if stop else 2)
    last = o.project.debug_workflow_receipts('route')[-1]
    if stop:
        assert last['scene_action']['next_action'] == 'release_owned_button'
        assert s.input_state()['leases'] and report['input_cleanup'] is None
    else:
        assert last['result']['after']['predicate_matched'] is True
    if route == 'text':
        assert 'private-step' not in json.dumps(report['steps'])


@pytest.mark.parametrize('route', ['text', 'workflow'])
@pytest.mark.parametrize('change', ['wrong-position', 'outcome-present', 'unsupported', 'input-lease'])
def test_frame_workflow_script_rejects_before_first_effect(frame, tmp_path, route, change):
    from test_qemu_text import author

    o, s, root = frame, frame.session, tmp_path / 'inventory'
    wf, projection = author(o.project, root, o.saved, runtime=False)
    plan = steps(root, wf, projection, route)
    if change == 'wrong-position':
        o.position[1] += 1
    if change == 'outcome-present':
        o.match_at = 0
    if change == 'unsupported':
        s.capabilities['scene_click'] = False
    if change == 'input-lease':
        s.vm._frame_key_owner = 'foreign'
    with pytest.raises(ValueError):
        s.script(script(canary(), *plan))
    assert not o.writes and not o.runs and not o.deliveries
    assert not o.project.debug_workflow_receipts('route')


@pytest.mark.parametrize('case', ['first-ready', 'hidden-first', 'first-unresolved', 'missing-item'])
def test_frame_script_resolves_visible_index_when_two_doors_share_a_verb(frame, tmp_path, case):
    from copy import deepcopy
    from test_qemu_text import author

    o, p, root = frame, frame.project, tmp_path / 'inventory'
    room = deepcopy(o.doc)
    left = room['objects'][0]
    right = dict(deepcopy(left), name='second-door', aliases=[], point=[179, 88],
                 area=dict(rect=[178, 87, 181, 90]))
    room['objects'].append(right)
    if case == 'hidden-first':
        left['visible'] = {'constant': False}
    if case in ('hidden-first', 'first-unresolved'):
        o.position[0] = 358
    scene = p.debug_save_scene('room', room, parent=o.saved['id'])
    wf, projection = author(p, root, scene, runtime=False)
    other = scene['definition']['objects'][1]['id']
    contract = wf['definition']['actions'][0]
    wf['definition']['actions'].append(dict(deepcopy(contract), name='second-step', object_id=other))
    if case == 'first-unresolved':
        contract['dependencies'][0]['status'] = 'unknown'
    wf = p.debug_save_workflow('route', wf['definition'], parent=wf['id'], resource_root=root)
    doc = projection['definition']
    doc['workflow_revision'] = wf['id']
    objects = doc['contexts'][0]['objects']
    extra = dict(deepcopy(objects[0]), id='other', label='Second', scene_object=other)
    extra['bindings'][0]['action'] = 'second-step'
    objects.append(extra)
    if case == 'missing-item':
        objects[0]['bindings'][0]['item'] = 'other'
    projection = p.debug_save_text_projection('words', doc, parent=projection['id'])
    plan = steps(root, wf, projection, 'text')
    if case in ('first-unresolved', 'missing-item'):
        with pytest.raises(ValueError):
            o.session.script(script(canary(), *plan))
        assert not o.writes and not o.deliveries and not o.runs
        assert not p.debug_workflow_receipts('route')
    else:
        report = saved(p, o.session, *plan)
        assert report['ok'], report['error']
        assert len(o.deliveries) == 2
        result = p.debug_workflow_receipts('route')[-1]
        assert result['object_id'] == (other if case == 'hidden-first' else contract['object_id'])


@pytest.mark.parametrize('mode', ['missing-on-act', 'missing-on-observe', 'reference',
                                  'number', 'null', 'runtime', 'runtime-direct'])
def test_script_motion_consent_precedes_first_effect(room, mode):
    o = room
    plan = steps(o.root, o.workflow, o.projection, 'workflow' if mode == 'runtime-direct' else 'text')
    for step in plan:
        step['position_cursor'] = True
    if mode == 'missing-on-act':
        del plan[1]['position_cursor']
    elif mode == 'missing-on-observe':
        del plan[0]['position_cursor']
    elif mode == 'reference':
        plan[1]['position_cursor'] = '$view.complete'
    elif mode == 'number':
        plan[0]['position_cursor'] = 1
    elif mode == 'null':
        plan[0]['position_cursor'] = None
    with pytest.raises(ValueError):
        o.session.script(script(canary(), *plan))
    assert not o.writes and not o.runs and not arm_count(o)


@pytest.mark.parametrize('observe,act', [(False, True), (True, False)])
def test_frame_script_cannot_upgrade_or_downgrade_observed_motion_consent(frame, tmp_path, observe, act):
    from test_qemu_text import author

    o, p, root = frame, frame.project, tmp_path / 'inventory'
    wf, projection = author(p, root, o.saved, runtime=False)
    plan = steps(root, wf, projection, 'text')
    plan[0]['position_cursor'], plan[1]['position_cursor'] = observe, act
    with pytest.raises(ValueError, match='same projection'):
        o.session.script(script(canary(), *plan))
    assert not o.writes and not o.runs and not o.deliveries
    assert not p.debug_workflow_receipts('route')
