"""Public projections over real FDB evidence and authored native boundaries."""
from copy import deepcopy
import json
import time

import pytest

from fdisbull.progressive_scenes import resource_inventory
from fdisbull.scene_bundles import identity
from fdisbull.scenes import SceneError
from test_qemu_dos_source_admission import owned
from test_qemu_runtime_memory import ADDRESS, ram
from test_qemu_movement import moving
from test_qemu_scene_interaction import frame
from test_qemu_scene_act import acting, arm_count, request, assert_stored


def author(project, root, scene, *, resolved=True, runtime=True):
    root.mkdir()
    (root / 'witness').write_bytes(b'authored resource')
    revision = scene['id']
    oid = scene['definition']['objects'][0]['id']
    inventory = resource_inventory(root, engine='DOS', profile='test', adapter='qemu-dos')
    contract = dict(name='private-step', kind='scene', scene_revision=revision, object_id=oid,
        dependencies=[dict(name='private-dependency', status='resolved' if resolved else 'unknown',
                           evidence=['private-source'])], evidence=['private-trigger'])
    version = '2' if runtime else '1'
    workflow = project.debug_save_workflow('route', dict(format='fdisbull-progressive-workflow-' + version,
        source=identity(project, 1), inventory=inventory, research=[], actions=[contract]), resource_root=root)
    obj = dict(id='private-actor', label='actor', aliases=[], description='An actor.', inventory=False,
        scene_object=oid, bindings=[dict(verb='step', item=None, action='private-step', dispatch=dict(kind='scene'))])
    projection = project.debug_save_text_projection('words', dict(format='fdisbull-text-projection-' + version,
        workflow_revision=workflow['id'], contexts=[dict(id='private-room', title='Room',
            description='A room.', scene_revision=revision, partial=True, objects=[obj])]))
    return workflow, projection


def command(obs):
    return dict(verb='step', target=obs['objects'][0]['id'], item=None,
                context_token=obs['context']['token'])


@pytest.fixture
def room(acting, tmp_path):
    o = acting
    o.root = tmp_path / 'resources'
    o.workflow, o.projection = author(o.project, o.root, o.info)
    return o


def test_public_physical_text_and_private_receipts(room):
    o = room
    o.session.spatial_policy('physical', fair_play=True)
    params = dict(projection='words', resource_root=str(o.root))
    reply = request(o, 'debug-text-observe', **params)
    assert reply['ok'], reply
    obs = reply['result']
    assert obs['complete'] and obs == o.session.text_observe(**params)
    assert obs['policy'] == dict(spatial_mode='physical', assisted_travel=False, fair_play=True)
    assert obs['objects'][0]['verbs'] == ['step']
    assert 'private' not in json.dumps(obs) and o.info['id'] not in json.dumps(obs)
    response = request(o, 'debug-text-act', request=command(obs), **params)
    assert response['ok'] and response['result']['status'] == 'success', response
    assert arm_count(o) == len(o.runs) == 1
    started, done = o.project.debug_workflow_receipts('route')
    assert started['attempt'] == done['attempt'] and done['status'] == 'returned'
    assert done['observation']['capture_context_verified'] and 'frame' not in done['observation']
    assert_stored(o, done['result'])
    assert o.session.text_act(request=command(obs), **params)['status'] != 'success'
    assert arm_count(o) == 1


def test_workflow_public_observation_and_action(room):
    o = room
    params = dict(workflow='route', action='private-step', resource_root=str(o.root))
    reply = request(o, 'debug-workflow-observe', **params)
    assert reply['ok'] and reply['result']['observation']['status'] == 'matched', reply
    assert not o.runs and not arm_count(o)
    response = request(o, 'debug-workflow-act', timeout_ms=3000, **params)
    assert response['ok'], response
    assert response['result']['receipt'] == o.project.debug_workflow_receipts('route')[-1]['id']
    assert arm_count(o) == 1


@pytest.mark.parametrize('route', ['workflow', 'text'])
def test_first_stop_remains_private_evidence_without_guest_retry(room, route):
    o, s = room, room.session
    o.stop_on = 1
    if route == 'workflow':
        with pytest.raises(SceneError) as exc:
            s.workflow_act('route', 'private-step', resource_root=o.root)
        assert exc.value.result['status'] == 'stopped'
    else:
        view = s.text_observe('words', resource_root=o.root)
        reply = s.text_act('words', command(view), resource_root=o.root)
        assert reply['status'] == 'incomplete' and not reply['complete']
        assert 'private' not in json.dumps(reply)
    assert arm_count(o) == len(o.runs) == 1 and len(o.reads) == o.reads_at_stop
    started, failed = o.project.debug_workflow_receipts('route')
    assert failed['status'] == 'failed' and started['attempt'] == failed['attempt']
    result = failed['scene_action']
    assert result['status'] == 'stopped' and result['action_wait']['stop'] == o.runs[0]
    assert_stored(o, result)


def test_unresolved_dependency_not_offered_or_dispatched(tmp_path, acting):
    o, root = acting, tmp_path / 'blocked'
    author(o.project, root, o.info, resolved=False)
    view = o.session.text_observe('words', resource_root=root)
    assert view['objects'][0]['verbs'] == []
    assert not o.session.text_act('words', command(view), resource_root=root)['complete']
    observation = o.session.workflow_observe('route', resource_root=root, action='private-step')
    assert observation['blocked_actions'] == ['private-step'] and observation['work_queue']
    with pytest.raises(ValueError, match='Unresolved'):
        o.session.workflow_act('route', 'private-step', resource_root=root)
    assert not o.runs and not arm_count(o)


@pytest.mark.parametrize('change', ['ram', 'policy', 'inventory', 'clock', 'extra', 'deadline', 'layer'])
def test_stale_or_invalid_request_refuses_before_input(room, change):
    o, s = room, room.session
    params = dict(projection='words', resource_root=o.root)
    cmd = command(s.text_observe(**params))
    if change == 'ram': o.ram[3] = 0
    if change == 'policy': s.spatial_policy('physical', fair_play=True)
    if change == 'inventory': (o.root / 'witness').write_bytes(b'changed')
    if change == 'clock': o.wire.receipt['virtual-ns'] += 1
    if change == 'extra': cmd['assisted'] = True
    if change == 'deadline': s._rpc_deadline = time.monotonic() - 1
    if change == 'layer': s._layer_active = ['overlay']
    if change in ('extra', 'deadline', 'layer'):
        with pytest.raises(TimeoutError if change == 'deadline' else ValueError):
            s.text_act(request=cmd, **params)
    else:
        result = s.text_act(request=cmd, **params)
        assert result['status'] in ('incomplete', 'rejected')
    assert not arm_count(o) and not o.runs


def test_dependency_inventory_rechecked_after_recognition(room):
    o, s = room, room.session
    check = s.scene_check
    def drift(*args, **kwargs):
        result = check(*args, **kwargs)
        (o.root / 'witness').write_bytes(b'drift')
        return result
    s.scene_check = drift
    with pytest.raises(ValueError, match='inventory drift'):
        s.workflow_act('route', 'private-step', resource_root=o.root)
    assert not o.runs and not arm_count(o)


def test_profile_separation(room):
    from test_scene_domain_integration import scene as frame_definition

    o, s, p = room, room.session, room.project
    doc = deepcopy(o.workflow['definition'])
    doc['format'] = 'fdisbull-progressive-workflow-1'
    with pytest.raises(ValueError, match='frame-backed'):
        p.debug_save_workflow('other', doc, resource_root=o.root)
    doc['format'] = 'fdisbull-progressive-workflow-2'
    doc['actions'][0]['kind'] = 'movement'
    with pytest.raises(ValueError, match='only scene'):
        p.debug_save_workflow('other', doc, resource_root=o.root)
    projection = dict(o.projection['definition'], format='fdisbull-text-projection-1')
    with pytest.raises(ValueError, match='profiles differ'):
        p.debug_save_text_projection('other', projection)
    frame = p.debug_save_scene('legacy', frame_definition(p))
    doc['actions'][0].update(kind='scene', scene_revision=frame['id'])
    with pytest.raises(ValueError, match='scene-3'):
        p.debug_save_workflow('other', doc, resource_root=o.root)
    assert not arm_count(o) and not o.runs


def test_legacy_frame_read_only(acting, monkeypatch, tmp_path):
    from fdisbull.qemu_observation_authority import ObservationAuthority
    from test_scene_domain_integration import scene as frame_definition

    o, s, p = acting, acting.session, acting.project
    frame = p.debug_save_scene('legacy', frame_definition(p))
    root = tmp_path / 'legacy'
    author(p, root, frame, runtime=False)
    with pytest.raises(ValueError, match='owned retained-frame'):
        s.workflow_observe('route', resource_root=root, action='private-step')
    s.vm.observation_authority = ObservationAuthority(s.vm)
    s.capabilities.update(frame_contract=True, frame_probe=True)
    monkeypatch.setattr(s, 'status', lambda: dict(state='stopped'))
    monkeypatch.setattr(s, 'frame_probe', lambda points: dict(frame['definition']['video'],
        frame_id=4, mode_id=19, state_revision=7, samples=[]))
    result = s.workflow_observe('route', resource_root=root, action='private-step')
    assert result['input_profile'] is None and result['observation']['status'] == 'matched', json.dumps(result['observation'])
    view = s.text_observe('words', resource_root=root)
    assert view['complete'] and view['objects'][0]['verbs'] == []
    with pytest.raises(ValueError, match='workflow-2'):
        s.workflow_act('route', 'private-step', resource_root=root)
    with pytest.raises(ValueError, match='projection-2'):
        s.text_act('words', command(view), resource_root=root)
    assert not arm_count(o) and not o.runs


def test_text_rechecks_inventory_after_final_recognition(room):
    o, s = room, room.session
    params = dict(projection='words', resource_root=o.root)
    cmd = command(s.text_observe(**params))
    check, calls = s.scene_check, []
    def drift(*args, **kwargs):
        result = check(*args, **kwargs)
        calls.append(result['observation'])
        if len(calls) == 3:
            (o.root / 'witness').write_bytes(b'drift')
        return result
    s.scene_check = drift
    assert s.text_act(request=cmd, **params)['status'] == 'incomplete'
    assert len(calls) == 3 and not arm_count(o) and not o.runs
    assert 'inventory drift' in o.project.debug_workflow_receipts('route')[-1]['error']['message']


def test_deadline_caps_nested_operations_and_restores_channels(room):
    o, s = room, room.session
    for timeout in [True, 0, 60001]:
        with pytest.raises(ValueError, match='timeout_ms'):
            s.workflow_act('route', 'private-step', resource_root=o.root, timeout_ms=timeout)
    original = s.scene_check
    inherited = s._rpc_deadline = time.monotonic() + 30
    seen = []
    def observe(*args, **kwargs):
        seen.append((s._rpc_deadline, s.vm.operation_deadline, s.vm.qmp.operation_deadline))
        return original(*args, **kwargs)
    s.scene_check = observe
    before = time.monotonic()
    s.workflow_act('route', 'private-step', resource_root=o.root, timeout_ms=2500)
    assert len(seen) == len(set(seen[0])) == 1
    assert before + 2.5 <= seen[0][0] < inherited
    assert s._rpc_deadline == inherited and s.vm.qmp.operation_deadline is None


def test_public_workflow_failure_exposes_first_stop_to_debugger(room):
    room.stop_on = 1
    reply = request(room, 'debug-workflow-act', workflow='route', action='private-step',
                    resource_root=str(room.root))
    assert not reply['ok'] and reply['error']['type'] == 'SceneError'
    result = reply['error']['result']
    assert result['status'] == 'stopped' and result['action_wait']['stop'] == room.runs[0]
    assert len(room.runs) == 1 and arm_count(room) == 1


def test_visible_but_unready_object_has_no_live_verb(room):
    room.ram[3] = 0
    view = room.session.text_observe('words', resource_root=room.root)
    assert view['complete'] and view['objects'][0]['verbs'] == []
    reply = room.session.text_act('words', command(view), resource_root=room.root)
    assert reply['status'] == 'rejected'
    assert not room.runs and not arm_count(room)


@pytest.mark.parametrize('boundary', ['process', 'checkpoint'])
def test_rebound_identical_scene_invalidates_target_even_with_new_token(room, boundary):
    o, s = room, room.session
    params = dict(projection='words', resource_root=o.root)
    old = s.text_observe(**params)
    if boundary == 'process':
        s._advance_epoch()
    else:
        s._checkpoint_epoch = getattr(s, '_checkpoint_epoch', 0) + 1
    assert not s.text_observe(**params)['complete']
    s.bind_runtime_memory('move-state', ADDRESS, length=4, expected_hex='4142',
                          provenance='independent fixture state', space='physical')
    fresh = s.text_observe(**params)
    assert fresh == s.text_observe(**params)
    assert old['objects'][0]['label'] == fresh['objects'][0]['label']
    assert old['context']['token'] != fresh['context']['token']
    assert old['context']['id'] != fresh['context']['id']
    assert old['objects'][0]['id'] != fresh['objects'][0]['id']
    assert s.text_act(request=command(old), **params)['status'] == 'rejected'
    mixed = dict(command(fresh), target=old['objects'][0]['id'])
    assert s.text_act(request=mixed, **params)['status'] == 'incomplete'
    assert not o.runs and not arm_count(o) and not o.project.debug_workflow_receipts('route')
    assert s.text_act(request=command(fresh), **params)['status'] == 'success'
    assert arm_count(o) == 1


@pytest.fixture
def positioned(frame, tmp_path):
    frame.root = tmp_path / 'click'
    frame.workflow, frame.projection = author(frame.project, frame.root, frame.saved, runtime=False)
    return frame


@pytest.mark.parametrize('route', ['text', 'workflow'])
@pytest.mark.parametrize('interrupt', [False, True])
def test_frame_workflow_positioned_click_and_private_first_stop(positioned, route, interrupt):
    o, s = positioned, positioned.session
    params = dict(resource_root=o.root)
    if interrupt:
        o.stop_on = 1
    recognized = s.workflow_observe('route', action='private-step', **params)
    assert recognized['input_profile'] == 'scene-1-positioned-click'
    assert not o.runs and not o.deliveries
    if route == 'text':
        view = s.text_observe('words', **params)
        assert view['objects'][0]['verbs'] == ['step']
        assert s.text_observe('words', **params) == view
        reply = s.text_act('words', command(view), **params)
        assert reply['status'] == ('incomplete' if interrupt else 'success')
        assert reply['complete'] is not interrupt
        assert set(reply) == {'status', 'complete', 'message'} and 'private' not in json.dumps(reply)
        assert s.text_act('words', command(view), **params)['status'] != 'success'
    elif interrupt:
        with pytest.raises(SceneError):
            s.workflow_act('route', 'private-step', **params)
    else:
        assert s.workflow_act('route', 'private-step', **params)['result']['complete']
    first, last = o.project.debug_workflow_receipts('route')
    assert first['attempt'] == last['attempt']
    assert last['status'] == ('failed' if interrupt else 'returned')
    result = last['scene_action' if interrupt else 'result']
    assert result['format'] == 'fdisbull-qemu-scene-click-1'
    assert result['delivery'] == 'observed-int33'
    assert result['status'] == ('stopped' if interrupt else 'matched')
    if interrupt:
        assert len(o.runs) == len(o.deliveries) == 1
        assert result['next_action'] == 'release_owned_button' and result['input']['release'] is None
        assert s.input_state()['leases']
    else:
        assert len(o.deliveries) == 2 and not s.input_state()['leases']
        assert result['input']['effect'] == 'press_and_release_observed'
        assert result['after']['frame']['frame_id'] > recognized['observation']['frame']['frame_id']


@pytest.mark.parametrize('change', ['replaced-frame', 'cursor-off', 'wrong-mode', 'source-changed',
                                     'clock-moved', 'stale-token', 'queue-owner'])
def test_positioned_click_checks_text_identity_before_input(positioned, change):
    o, s = positioned, positioned.session
    params = dict(resource_root=o.root)
    view = s.text_observe('words', **params)
    assert view['objects'][0]['verbs'] == ['step']
    cmd = command(view)
    if change == 'replaced-frame':
        o.frame_id += 1
    elif change == 'cursor-off':
        o.position[0] -= 2
        assert s.text_observe('words', **params)['objects'][0]['verbs'] == []
        with pytest.raises(ValueError):
            s.workflow_act('route', 'private-step', **params)
    elif change == 'wrong-mode':
        probe = s.frame_probe
        s.frame_probe = lambda points: dict(probe(points), mode_id=2)
    elif change == 'source-changed':
        (o.root / 'witness').write_bytes(b'replaced')
    elif change == 'clock-moved':
        clock = s.clock_observe
        s.clock_observe = lambda: dict(clock(), virtual_ns=123456789)
    elif change == 'queue-owner':
        s.vm._frame_key_owner = object()
    else:
        cmd['context_token'] = 'expired'
    assert s.text_act('words', cmd, **params)['status'] != 'success'
    assert not o.runs and not o.deliveries


def test_positioned_click_rechecks_frame_after_workflow_matching(positioned, monkeypatch):
    from fdisbull.progressive_scenes import WorkflowHandle
    o, s = positioned, positioned.session
    original = WorkflowHandle._fresh
    calls = []

    def refresh(self):
        original(self)
        calls.append(True)
        if len(calls) == 2:
            o.frame_id += 1
    monkeypatch.setattr(WorkflowHandle, '_fresh', refresh)
    with pytest.raises(ValueError, match='raster|frame'):
        s.workflow_act('route', 'private-step', resource_root=o.root)
    assert len(calls) >= 2 and not o.runs and not o.deliveries


def test_frame_click_does_not_offer_unresolved_actions(tmp_path, frame):
    o, s = frame, frame.session
    root = tmp_path / 'locked'
    author(o.project, root, o.saved, resolved=False, runtime=False)
    view = s.text_observe('words', resource_root=root)
    assert view['objects'][0]['verbs'] == []
    with pytest.raises(ValueError, match='Unresolved'):
        s.workflow_act('route', 'private-step', resource_root=root)
    assert not o.runs and not o.deliveries


def test_frame_text_envelope_preserves_reads_and_counts_nested_input(positioned):
    from fdisbull.qemu_machine import _machine_operation_guard
    from fdisbull.qemu_session_revision import session_revision

    o, s = positioned, positioned.session
    original, control = s.frame_probe, session_revision(s.vm)
    s.frame_probe = lambda points: dict(original(points), **control.snapshot())
    before = control.snapshot()
    params = dict(resource_root=o.root)
    observed = s.text_observe('words', **params)
    assert observed['objects'][0]['verbs'] == ['step']
    assert s.text_observe('words', **params) == observed and control.snapshot() == before
    # A rejected request has no input operation to count.
    reply = s.text_act('words', dict(command(observed), context_token='old'), **params)
    assert reply['status'] == 'rejected' and control.snapshot() == before
    _machine_operation_guard(s.vm, 'write_memory')
    assert s.text_act('words', command(observed), **params)['status'] == 'rejected'
    fresh = s.text_observe('words', **params)
    assert not o.runs and not o.deliveries
    revision = control.snapshot()['state_revision']
    assert s.text_act('words', command(fresh), **params)['status'] == 'success'
    assert control.snapshot()['state_revision'] > revision and len(o.deliveries) == 2


def test_frame_inventory_change_after_last_recognition_refuses_press(positioned, monkeypatch):
    from fdisbull.qemu_scene_interaction import _BoundScene
    o, s = positioned, positioned.session
    observe = _BoundScene.observe
    calls = []

    def changed(bound, *args, **kwargs):
        result = observe(bound, *args, **kwargs)
        calls.append(True)
        if getattr(bound.owner, '_scene_click_active', False):
            (o.root / 'witness').write_bytes(b'drift during click observation')
        return result

    monkeypatch.setattr(_BoundScene, 'observe', changed)
    with pytest.raises(ValueError, match='inventory drift'):
        s.workflow_act('route', 'private-step', resource_root=o.root)
    assert len(calls) == 2 and not o.runs and not o.deliveries
    assert o.project.debug_workflow_receipts('route')[-1]['status'] == 'failed'


def test_click_publication_failure_keeps_completed_input_without_replay(positioned, monkeypatch):
    from fdisbull.progressive_scenes import WorkflowHandle

    o, s = positioned, positioned.session
    write = WorkflowHandle._receipt
    def once(handle, record):
        if record['status'] == 'returned':
            raise OSError('private publication failed')
        return write(handle, record)
    monkeypatch.setattr(WorkflowHandle, '_receipt', once)
    params = dict(resource_root=o.root)
    request = command(s.text_observe('words', **params))
    reply = s.text_act('words', request, **params)
    assert reply == dict(status='incomplete', complete=False, message='Action unavailable or incomplete.')
    first, last = o.project.debug_workflow_receipts('route')
    assert first['attempt'] == last['attempt'] and last['status'] == 'failed'
    assert 'result' not in last and last['scene_action']['input']['effect'] == 'press_and_release_observed'
    assert last['scene_action']['status'] == 'matched'
    assert s.text_act('words', request, **params)['status'] == 'rejected'
    assert len(o.deliveries) == 2 and not s.input_state()['leases']


@pytest.mark.parametrize('invalid', ['true', 1, [], None])
def test_motion_opt_in_is_a_boolean_control_outside_the_player_command(positioned, invalid):
    o, s = positioned, positioned.session
    params = dict(resource_root=o.root)
    view = s.text_observe('words', **params)
    with pytest.raises(ValueError, match='position_cursor'):
        s.workflow_act('route', 'private-step', **params, position_cursor=invalid)
    with pytest.raises(ValueError, match='position_cursor'):
        s.text_observe('words', **params, position_cursor=invalid)
    with pytest.raises(ValueError, match='position_cursor'):
        s.text_act('words', command(view), **params, position_cursor=invalid)
    with pytest.raises(ValueError, match='Invalid QEMU text action'):
        s.text_act('words', dict(command(view), position_cursor=True), **params)
    assert not o.runs and not o.deliveries and not o.project.debug_workflow_receipts('route')
