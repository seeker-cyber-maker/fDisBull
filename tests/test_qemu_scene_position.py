"""Host-only motion feedback tests over the actual scene and input operations."""
from copy import deepcopy
import time

import pytest

from fdisbull.project import Project
from fdisbull.scenes import SceneError
from test_qemu_dos_source_admission import owned
from test_qemu_runtime_memory import ram
from test_qemu_movement import moving
from test_qemu_scene_interaction import frame, public


@pytest.fixture
def motion(frame):
    o, s = frame, frame.session
    o.position = [308, 82]
    o.args['position_cursor'] = True
    o.edges, o.raw, o.deltas = [], list(o.position), []
    o.ratio, o.buttons, o.driver = [8, 16], 0, 'pinned'
    o.after = None
    o.match_at = 6
    o.counts = [0, 0]

    def cursor(**kwargs):
        if kwargs.get('stream') is not None:
            assert kwargs['stream'] == 'stream' and kwargs['frame_id'] == o.frame_id
        edges = {phase: dict(left=dict(count=int(len(o.edges) >= i),
            last_position=list(o.position) if len(o.edges) >= i else [0, 0]))
            for i, phase in ((1, 'press'), (2, 'release'))}
        return dict(run=s.run_id, runtime_epoch=s._runtime_epoch, checkpoint_epoch=s._checkpoint_epoch,
            raster=dict(stream='stream', epoch=1, configuration_generation=1, frame_id=o.frame_id,
                        session_id=o.session_id, mode_id=1),
            position=list(o.position), raw_position=list(o.raw), clock=s.clock_observe(),
            buttons=o.buttons, button_edges=edges, minimum=[0, 0], maximum=[639, 199],
            mickeys_per_eight_units=list(o.ratio), sensitivity_coefficients=[256, 256],
            position_remainders=[0, 0], driver_mickeys=list(o.counts),
            driver=o.driver, authority=dict(owner_lifetime=o.session_id))
    s.observe_int33_mouse = cursor
    execute = s._clock_advance_with_hooks
    def execution(delta, *, timeout_ms):
        pending = list(s._input_storage()['pending'])
        result = execute(delta, timeout_ms=timeout_ms)
        rel = [0, 0]
        for item in pending:
            event = item['event']
            if event['type'] == 'btn':
                o.buttons = int(event['data']['down'])
                o.edges.append(o.buttons)
            else:
                assert event['type'] == 'rel'
                axis = ('x', 'y').index(event['data']['axis'])
                rel[axis] = event['data']['value']
                o.counts[axis] += rel[axis]
                o.raw[axis] += rel[axis] // (axis+1)
        if any(rel):
            o.position = [o.raw[0] & ~1, o.raw[1]]
            o.deltas.append(rel)
        if o.after is not None:
            o.after(result)
        return result
    s._clock_advance_with_hooks = execution
    return o


@pytest.mark.parametrize('origin,packets', [
    ([308, 82], [[4, 4], [4, 4], [2, 4]]),
    ([324, 92], [[-4, -4], [-2, -4]]),
    ([318, 88], []),
    ([318, 87], [[0, 2]]),
    ([310, 88], [[4, 0], [4, 0]]),
])
def test_public_exact_motion_then_one_press_and_newer_outcome(motion, origin, packets):
    o = motion
    o.position, o.raw = list(origin), list(origin)
    o.match_at = len(packets) + 3
    reply = public(o, 'debug-scene-click', **o.args)
    assert reply['ok'], reply
    value = reply['result']
    movement = value['positioning']
    assert movement['origin'] == origin and movement['planned'] == len(packets)
    assert [step['counts'] for step in movement['steps']] == packets == o.deltas
    assert all(step['outcome'] == 'confirmed' for step in movement['steps'])
    assert movement['landing']['position'] == [318, 88]
    assert value['input']['before']['raster']['frame_id'] == movement['landing']['frame_id']
    assert value['after']['frame']['frame_id'] > movement['landing']['frame_id']
    assert value['guest_elapsed_ns'] == (50*len(packets) + 112)*1_000_000
    assert o.edges == [1, 0] and not o.writes
    assert o.session._fair_play and o.session._spatial_mode == 'physical'
    with Project(o.project.path) as project:
        stored = project.debug_scene_observation(value['observation'])
        assert stored['result']['positioning'] == movement
        if packets:
            landing = project.debug_scene_observation(movement['landing_observation'])['result']
            assert landing['status'] == 'matched' and landing['initial_outcome'] is False


@pytest.mark.parametrize('fault', ['default', 'integer', 'none', 'delivery', 'ratio', 'limit', 'budget'])
def test_position_requires_explicit_bounded_plan(motion, fault):
    o = motion
    if fault == 'default':
        del o.args['position_cursor']
    elif fault == 'integer':
        o.args['position_cursor'] = 1
    elif fault == 'none':
        o.args['position_cursor'] = None
    elif fault == 'delivery':
        del o.args['delivery']
    elif fault == 'ratio':
        o.ratio = [16, 16]
    elif fault == 'limit':
        o.position = o.raw = [0, 88]
    else:
        o.position = o.raw = [302, 88]
    reply = public(o, 'debug-scene-click', **o.args)
    assert not reply['ok']
    assert not o.edges and not o.deliveries and not o.runs and not o.closed


@pytest.mark.parametrize('stop', [1, 2, 3, 4, 5, 6])
def test_stop_never_restarts_motion_or_releases_held_button(motion, stop):
    o = motion
    o.stop_on = stop
    reply = public(o, 'debug-scene-click', **o.args)
    assert not reply['ok']
    result = reply['error']['result']
    assert result['status'] == 'stopped' and result['stop']['outcome'] == 'breakpoint'
    assert len(o.runs) == stop and max(o.probes) < stop
    if stop <= 3:
        assert result['input'] is None and not o.edges
        assert result['positioning']['landing'] is None
    elif stop in (4, 5):
        assert o.edges == [1] and result['next_action'] == 'release_owned_button'
    else:
        assert o.edges == [1, 0] and not o.session.input_state()['leases']
    assert not o.closed


@pytest.mark.parametrize('fault', ['wrong-target', 'wrong-raw', 'driver', 'ratio', 'buttons',
    'unacknowledged', 'hook', 'pending', 'stale-frame', 'scene', 'outcome', 'overshoot'])
def test_first_bad_motion_or_lost_precondition_refuses_press(motion, fault):
    o, s = motion, motion.session
    def change(run):
        if fault == 'wrong-target':
            o.position[0] += 2
        elif fault == 'wrong-raw':
            o.raw[0] += 1
        elif fault == 'driver':
            o.driver = 'changed'
        elif fault == 'ratio':
            o.ratio = [16, 16]
        elif fault == 'buttons':
            o.buttons = 1
        elif fault == 'unacknowledged':
            run['input_delivery']['sequences'] = []
        elif fault == 'hook':
            run['hook_hits'] = [dict(observer='fixture')]
        elif fault == 'pending':
            s._automatic_internal_pending = dict(reason='authored')
        elif fault == 'stale-frame':
            o.frame_id = 1
        elif fault == 'scene':
            o.background = 255
        elif fault == 'outcome':
            o.match_at = 1
        elif fault == 'overshoot':
            o.now += 40_000_000
            run['clock_budget']['stopped_ns'] = o.now
    o.after = change
    with pytest.raises(SceneError) as failure:
        s.scene_click(**o.args)
    result = failure.value.result
    assert not result['complete'] and result['input'] is None
    assert not o.edges and len(o.deltas) == 1 and len(o.runs) == 1
    assert result['positioning']['landing'] is None
    if fault == 'hook':
        assert result['status'] == 'stopped' and result['stop']['hook_hits'] and max(o.probes) == 0
    if fault in ('scene', 'outcome'):
        assert result['status'] == 'scene-changed'
    if fault == 'overshoot':
        assert result['status'] == 'timeout'
    assert not o.closed


@pytest.mark.parametrize('fault', ['scene', 'driver', 'epoch', 'deadline', 'storage', 'transport'])
def test_landing_failure_keeps_motion_and_sends_no_press(motion, monkeypatch, fault):
    from fdisbull.scenes import SceneHandle
    o, s = motion, motion.session
    def change(run):
        if len(o.deltas) != 3:
            return
        if fault == 'scene':
            o.background = 255
        elif fault == 'driver':
            o.driver = 'changed'
        elif fault == 'epoch':
            s._runtime_epoch = 'changed'
        elif fault == 'deadline':
            from fdisbull import qemu_scene_interaction
            monkeypatch.setattr(qemu_scene_interaction, 'time', type('Clock', (),
                {'monotonic': staticmethod(lambda: s.vm.operation_deadline + 1)}))
        elif fault == 'transport':
            raise TimeoutError('lost motion acknowledgement')
    o.after = change
    store = SceneHandle._store
    def fail_store(handle, result, **kwargs):
        if fault == 'storage' and o.deltas:
            raise OSError('lost scene persistence')
        return store(handle, result, **kwargs)
    monkeypatch.setattr(SceneHandle, '_store', fail_store)
    with pytest.raises(SceneError) as failure:
        s.scene_click(**o.args)
    result = failure.value.result
    assert not result['complete'] and result['input'] is None
    assert len(o.deltas) == 3 and not o.edges
    assert len(result['positioning']['steps']) == 3
    assert result['before_observation']
    if fault in ('deadline', 'storage', 'transport'):
        assert o.closed and s.vm._fdisbull_control_quarantine


@pytest.mark.parametrize('prior', ['button', 'key', 'relative', 'schedule', 'frame-owner', 'save-stop'])
def test_prior_ownership_refuses_positioning_without_repair(motion, prior):
    o, s = motion, motion.session
    if prior == 'button':
        s.mouse_button_down('left')
    elif prior == 'key':
        s.keyboard_key_down('a')
    elif prior == 'relative':
        s.mouse_move_relative(1, 1)
    elif prior == 'schedule':
        s._input_storage()['schedule'] = dict(bound=True)
    elif prior == 'frame-owner':
        s.vm._frame_key_owner = {'owned': True}
    else:
        s._dos_save_witness = {'safe_stop': True}
    before = deepcopy(s._input_storage())
    with pytest.raises(ValueError):
        s.scene_click(**o.args)
    assert s._input_storage() == before
    assert not o.runs and not o.edges and not o.closed


def test_motion_and_click_share_stricter_rpc_deadline(motion):
    from copy import copy
    o, s = motion, motion.session
    s.vm.gdb = copy(o.peer)
    s.vm.operation_deadline = time.monotonic() + 4
    s._rpc_deadline = time.monotonic() + 3
    previous = s._rpc_deadline, s.vm.operation_deadline, o.peer.operation_deadline
    execute = s._clock_advance_with_hooks
    def bounded(delta, *, timeout_ms):
        assert s._deadline == s.vm.operation_deadline == o.peer.operation_deadline == s.vm.gdb.operation_deadline
        assert s._deadline <= previous[0] and 0 < timeout_ms <= 3000
        return execute(delta, timeout_ms=timeout_ms)
    s._clock_advance_with_hooks = bounded
    value = s.scene_click(**o.args)
    assert value['complete'] and value['guest_elapsed_ns'] == 262_000_000
    assert previous == (s._rpc_deadline, s.vm.operation_deadline, o.peer.operation_deadline)
    assert s._deadline is None and s.vm.gdb.operation_deadline == previous[2]


def test_exact_budget_includes_motion_and_click(motion):
    o, s = motion, motion.session
    o.doc['objects'][0]['guest_ms'] = 262
    o.project.debug_save_scene('room', o.doc, parent=o.saved['id'])
    result = s.scene_click(**o.args)
    assert result['complete'] and result['guest_elapsed_ns'] == result['requested_virtual_ns']
    assert len(o.runs) == 6 and len(o.edges) == 2


def test_large_admitted_motion_can_only_take_first_step_before_stop(motion):
    o, s = motion, motion.session
    o.position, o.raw = [190, 88], [190, 88]
    o.doc['objects'][0]['guest_ms'] = 1712
    o.project.debug_save_scene('room', o.doc, parent=o.saved['id'])
    o.stop_on = 1
    with pytest.raises(SceneError) as error:
        s.scene_click(**o.args)
    result = error.value.result
    assert result['positioning']['planned'] == 32 and result['status'] == 'stopped'
    assert o.deltas == [[4, 0]] and not o.edges and result['input'] is None


def _motion_route(o, tmp_path, *, resolved=True):
    from test_qemu_text import author
    o.root = tmp_path / 'motion-resources'
    author(o.project, o.root, o.saved, resolved=resolved, runtime=False)
    return dict(resource_root=o.root, position_cursor=True)


def _motion_command(view):
    from test_qemu_text import command
    return command(view)


@pytest.mark.parametrize('route', ['workflow', 'text'])
def test_frame_motion_requires_opt_in_and_confirms_before_press(motion, tmp_path, route):
    import json
    o, s = motion, motion.session
    options = _motion_route(o, tmp_path)
    ordinary = dict(resource_root=o.root)
    assert s.workflow_observe('route', action='private-step', **ordinary)['input_profile'] is None
    stationary = s.text_observe('words', **ordinary)
    assert stationary['objects'][0]['verbs'] == []
    if route == 'workflow':
        with pytest.raises(ValueError):
            s.workflow_act('route', 'private-step', **ordinary)
    else:
        assert s.text_act('words', _motion_command(stationary), **ordinary)['status'] != 'success'
    assert not o.runs and not o.deltas and not o.edges and not o.deliveries
    prior = len(o.project.debug_workflow_receipts('route'))
    ready = s.workflow_observe('route', action='private-step', **options)
    assert ready['input_profile'] == 'scene-1-motion-click'
    view = s.text_observe('words', **options)
    assert view['objects'][0]['verbs'] == ['step'] and view == s.text_observe('words', **options)
    assert 'private' not in json.dumps(view)
    assert not o.runs and not o.deliveries and o.position == [308, 82]
    observed = []
    o.after = lambda run: observed.append((list(o.position), list(o.edges)))
    if route == 'workflow':
        assert s.workflow_act('route', 'private-step', **options)['result']['complete']
    else:
        reply = s.text_act('words', _motion_command(view), **options)
        assert reply['status'] == 'success' and reply['complete']
        assert set(reply) == {'status', 'message', 'complete'} and 'private' not in json.dumps(reply)
    started, done = o.project.debug_workflow_receipts('route')[prior:]
    assert started['attempt'] == done['attempt'] and done['status'] == 'returned'
    result = done['result']
    assert result['input']['effect'] == 'press_and_release_observed'
    movement = result['positioning']
    assert [step['counts'] for step in movement['steps']] == o.deltas == [[4, 4], [4, 4], [2, 4]]
    assert all(step['outcome'] == 'confirmed' for step in movement['steps'])
    assert result['input']['before']['raster']['frame_id'] == movement['landing']['frame_id']
    assert observed[:4] == [([312, 84], []), ([316, 86], []), ([318, 88], []), ([318, 88], [1])]
    assert o.edges == [1, 0] and not s.input_state()['leases'] and not o.writes


def test_motion_text_tokens_cannot_authorize_the_other_channel(motion, tmp_path):
    o, s = motion, motion.session
    # Both channels can click here. An off-target refusal would hide a token mixup.
    o.position, o.raw = [318, 88], [318, 88]
    active = _motion_route(o, tmp_path)
    ordinary = dict(resource_root=o.root)
    stationary = s.text_observe('words', **ordinary)
    moving_view = s.text_observe('words', **active)
    assert stationary['objects'][0]['verbs'] == moving_view['objects'][0]['verbs'] == ['step']
    assert stationary['context']['token'] != moving_view['context']['token']
    for options, current, foreign in ((active, moving_view, stationary), (ordinary, stationary, moving_view)):
        cmd = dict(_motion_command(current), context_token=foreign['context']['token'])
        assert s.text_act('words', cmd, **options)['status'] == 'rejected'
    assert not o.project.debug_workflow_receipts('route')
    assert not o.runs and not o.deliveries and not o.edges


@pytest.mark.parametrize('fault', ['calibration', 'budget', 'unresolved'])
def test_motion_route_refuses_unavailable_plan_before_input(motion, tmp_path, fault):
    o, s = motion, motion.session
    if fault == 'calibration':
        o.ratio = [16, 16]
    if fault == 'budget':
        # Four 50 ms packets plus the 112 ms press/release exceed 300 ms.
        o.position, o.raw = [302, 88], [302, 88]
    options = _motion_route(o, tmp_path, resolved=fault != 'unresolved')
    if fault != 'unresolved':
        assert s.workflow_observe('route', action='private-step', **options)['input_profile'] is None
    view = s.text_observe('words', **options)
    assert view['objects'][0]['verbs'] == []
    assert s.text_act('words', _motion_command(view), **options)['status'] != 'success'
    with pytest.raises(ValueError):
        s.workflow_act('route', 'private-step', **options)
    assert not o.runs and not o.deliveries and not o.deltas and not o.edges and not o.writes


@pytest.mark.parametrize('route', ['workflow', 'text'])
@pytest.mark.parametrize('fault', ['scene', 'owner', 'stop', 'resources'])
def test_motion_route_stops_after_first_packet_and_retains_private_evidence(motion, tmp_path, route, fault):
    import json
    o, s = motion, motion.session
    options = _motion_route(o, tmp_path)
    if fault == 'stop':
        o.stop_on = 1

    def change(run):
        if len(o.deltas) != 1:
            return
        if fault == 'scene':
            o.background = 255
        elif fault == 'owner':
            s._runtime_epoch = 'foreign-epoch'
        elif fault == 'resources':
            (o.root / 'witness').write_bytes(b'changed after first motion packet')
    o.after = change
    if route == 'workflow':
        with pytest.raises(SceneError):
            s.workflow_act('route', 'private-step', **options)
    else:
        view = s.text_observe('words', **options)
        reply = s.text_act('words', _motion_command(view), **options)
        assert reply['status'] == 'incomplete' and not reply['complete']
        assert set(reply) == {'status', 'message', 'complete'} and 'private' not in json.dumps(reply)
    assert o.deltas == [[4, 4]] and len(o.runs) == 1 and not o.edges and not o.writes
    started, failed = o.project.debug_workflow_receipts('route')
    assert started['attempt'] == failed['attempt'] and failed['status'] == 'failed'
    action = failed['scene_action']
    assert not action['complete'] and action['input'] is None
    assert [step['counts'] for step in action['positioning']['steps']] == [[4, 4]]
    assert action['positioning']['landing'] is None
    if fault == 'stop':
        assert action['status'] == 'stopped' and action['stop']['outcome'] == 'breakpoint'
    if fault == 'scene':
        assert action['status'] == 'scene-changed'
