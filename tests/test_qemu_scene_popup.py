"""Two guarded GUI actions over the real scene evaluator and a stopped peer."""
from copy import deepcopy

import pytest

from fdisbull.project import Project
from fdisbull.scenes import SceneError
from test_qemu_dos_source_admission import owned
from test_qemu_runtime_memory import ram
from test_qemu_movement import moving
from test_qemu_scene_act import script
from test_qemu_scene_interaction import frame, public
from test_qemu_scene_position import motion
from test_qemu_scene_script import canary, saved


def popup_scene(source, point=(155, 84)):
    doc = deepcopy(source)
    black = dict(pixels=dict(samples=[dict(x=2, y=1, rgb=[0, 0, 0])]))
    doc['handlers'] = [dict(name='continue', point=list(point), when=black,
        action=dict(kind='click', hold_ms=12), outcome={'not': deepcopy(black)})]
    doc['objects'][0].update(guest_ms=800, ready={'not': deepcopy(black)})
    return doc


@pytest.fixture
def popup(motion):
    o, s = motion, motion.session
    o.doc = popup_scene(o.doc)
    o.saved = o.project.debug_save_scene('room', o.doc, parent=o.saved['id'])
    o.args.update(handle_popups=True, scene=o.saved['id'])
    o.match_at = 10000
    # Keep actual driver counts and the last position of each edge while
    # later motion moves the current position away from the first click.
    cursor = s.observe_int33_mouse
    o.last = {}
    def observe(**kwargs):
        current = cursor(**kwargs)
        for phase, button in [('press', 1), ('release', 0)]:
            current['button_edges'][phase]['left'] = dict(
                count=o.edges.count(button), last_position=list(o.last.get(button, [0, 0])))
        return current
    s.observe_int33_mouse = observe
    def update(result):
        if len(o.edges) != getattr(o, 'edge_count', 0):
            o.last[o.edges[-1]] = list(o.position)
            o.edge_count = len(o.edges)
        if len(o.edges) >= 2:
            o.colors[2] = 255
        if len(o.edges) >= 4:
            o.colors[3] = 255
    o.after = update
    return o


def replace(o):
    o.saved = o.project.debug_save_scene('room', o.doc, parent=o.saved['id'])
    o.args['scene'] = o.saved['id']


def alternatives(o):
    # The first declared button is inactive. Its outcome already matches.
    inactive = dict(pixels=dict(samples=[dict(x=4, y=1, rgb=[255, 255, 255])]))
    o.colors[4] = 0
    o.doc['handlers'].insert(0, dict(name='retry', point=[157, 85], when=inactive,
        action=dict(kind='click', hold_ms=12), outcome={'not': deepcopy(inactive)}))


@pytest.mark.parametrize('route', ['public', 'saved'])
def test_select_only_the_recognized_popup_on_the_admitted_frame(popup, route):
    o = popup
    alternatives(o)
    replace(o)
    if route == 'saved':
        report = saved(o.project, o.session, dict(o.args, op='scene-click'))
        assert report['ok']
        result = report['steps'][0]['result']
    else:
        reply = public(o, 'debug-scene-click', **o.args)
        assert reply['ok'], reply
        result = reply['result']
    assert result['complete'] and result['popup']['name'] == 'continue'
    first = o.project.debug_scene_observation(result['popup']['observation'])['result']
    assert first['handler_name'] == 'continue' and first['positioning']['landing']['position'] == [310, 84]
    assert o.edges == [1, 0, 1, 0] and not o.writes


@pytest.mark.parametrize('fault', ['two', 'duplicate-name', 'same-point', 'target-area', 'invalid-inactive'])
def test_ambiguous_popup_catalog_rejects_the_entire_script_before_input(popup, fault):
    o = popup
    alternatives(o)
    hidden, actual = o.doc['handlers']
    if fault == 'two':
        o.colors[4] = 255
    elif fault == 'duplicate-name':
        hidden['name'] = actual['name']
    elif fault == 'same-point':
        hidden['point'] = list(actual['point'])
    elif fault == 'target-area':
        hidden['point'] = [159, 88]
    else:
        hidden['action'] = dict(kind='press', key='enter')
    replace(o)
    with pytest.raises(ValueError):
        o.session.script(script(canary(), dict(o.args, op='scene-click')))
    assert not o.runs and not o.deltas and not o.edges and not o.deliveries and not o.writes


@pytest.mark.parametrize('change_at', ['motion', 'dismissal'])
def test_new_popup_never_replaces_the_admitted_control_or_starts_another_click(popup, change_at):
    o = popup
    alternatives(o)
    replace(o)
    update = o.after

    def switch(result):
        update(result)
        if change_at == 'motion' or len(o.edges) == 2:
            o.colors[2], o.colors[4] = 255, 255
    o.after = switch
    with pytest.raises(SceneError) as error:
        o.session.scene_click(**o.args)
    result = error.value.result
    assert result['popup']['name'] == 'continue' and not result['complete']
    assert result['input'] is None and o.edges == ([] if change_at == 'motion' else [1, 0])
    assert not o.session.input_state()['leases'] and not o.writes


def test_public_popup_requires_two_observed_releases_and_durable_evidence(popup):
    o = popup
    reply = public(o, 'debug-scene-click', **o.args)
    assert reply['ok'], reply
    result = reply['result']
    assert result['complete'] and result['status'] == 'matched'
    assert result['popup']['name'] == 'continue' and result['popup']['complete']
    assert result['popup']['status'] == 'matched'
    assert result['popup']['guest_elapsed_ns'] == 162_000_000
    assert result['guest_elapsed_ns'] == 374_000_000
    assert result['requested_virtual_ns'] == 800_000_000
    assert o.edges == [1, 0, 1, 0] and o.deltas == [[2, 4], [4, 4], [4, 4]]
    assert not o.writes and not o.session.input_state()['leases']
    with Project(o.project.path) as project:
        check = lambda key: project.debug_scene_observation(key)['result']
        persisted = check(result['observation'])
        assert persisted['popup'] == result['popup']
        first = check(persisted['popup']['observation'])
        assert first['handler_name'] == 'continue' and 'action_object' not in first
        assert first['input']['effect'] == persisted['input']['effect'] == 'press_and_release_observed'
        assert first['after']['handlers'] == [] and first['after']['predicate_matched'] is True
        new = check(persisted['before_observation'])
        assert new['frame']['frame_id'] == first['after']['frame']['frame_id']
        assert new['availability']['ready'] is True and new['initial_outcome'] is False


def test_duplicate_popup_name_is_ambiguous_even_if_only_one_guard_matches(popup):
    from fdisbull.scenes import SceneHandle

    o = popup
    alternatives(o)
    o.doc['handlers'][0]['name'] = 'continue'
    replace(o)
    observed = SceneHandle(o.session, o.saved['id'])._observe('door')
    assert observed['handlers'] == ['continue'] and observed['status'] == 'ambiguous'
    assert observed['conflicts'] == [dict(kind='handler-identity', name='continue')]
    assert not o.runs and not o.deltas and not o.edges and not o.deliveries


def test_no_popup_runs_only_the_object(popup):
    o = popup
    o.colors[2], o.match_at = 255, 6
    result = o.session.scene_click(**o.args)
    assert result['complete'] and not result.get('popup')
    assert o.edges == [1, 0]


@pytest.mark.parametrize('fault', ['no-opt-in', 'bad-flag', 'no-motion', 'compact', 'no-handler',
    'multiple', 'keyboard', 'middle', 'constant', 'already', 'overlap', 'budget', 'ambiguous', 'stale'])
def test_invalid_popup_never_moves_the_cursor(popup, fault):
    o = popup
    first = o.doc['handlers'][0]
    if fault == 'no-opt-in': del o.args['handle_popups']
    elif fault == 'bad-flag': o.args['handle_popups'] = 1
    elif fault == 'no-motion': del o.args['position_cursor']
    elif fault == 'compact': o.args['compact'] = True
    elif fault == 'no-handler': o.doc['handlers'] = []
    elif fault == 'multiple': o.doc['handlers'].append(dict(first, name='retry'))
    elif fault == 'keyboard': first['action'] = dict(kind='press', key='a')
    elif fault == 'middle': first['action']['button'] = 'middle'
    elif fault == 'constant': first['when'] = dict(constant=True)
    elif fault == 'already': first['outcome'] = deepcopy(first['when'])
    elif fault == 'overlap': first['point'] = [159, 88]
    elif fault == 'budget': o.doc['objects'][0]['guest_ms'] = 373
    elif fault == 'ambiguous': o.project.debug_save_scene('second', o.doc)
    elif fault == 'stale': o.args['frame_id'] += 1
    replace(o)
    with pytest.raises(ValueError):
        o.session.scene_click(**o.args)
    assert not o.edges and not o.deltas and not o.runs and not o.deliveries


@pytest.mark.parametrize('stop', range(1, 10))
@pytest.mark.parametrize('route', ['public', 'saved'])
def test_no_reissue_after_an_interrupted_phase(popup, stop, route):
    o = popup
    o.stop_on = stop
    if route == 'public':
        reply = public(o, 'debug-scene-click', **o.args)
        assert not reply['ok']
        result = reply['error']['result']
    else:
        report = saved(o.project, o.session, dict(o.args, op='scene-click'),
                       dict(op='assert', value=1, equals=1))
        assert not report['ok'] and len(report['steps']) == 1
        assert report['input_cleanup'] is None
        result = report['steps'][0]['result']
    assert result['status'] == 'stopped' and not result['complete']
    assert result['popup']['complete'] is (stop > 4)
    assert result['stop']['outcome'] == 'breakpoint'
    assert bool(o.session.input_state()['leases']) is (stop in (2, 3, 7, 8))
    assert result['next_action'] == ('release_owned_button' if stop in (2, 3, 7, 8) else None)
    assert len(o.runs) == stop and max(o.probes) < stop
    assert o.edges == [int(i in (2, 7)) for i in (2, 4, 7, 9) if i <= stop]
    assert not o.closed and not o.writes
    if stop <= 4:
        assert result['input'] is None
        stored = o.project.debug_scene_observation(result['popup']['observation'])['result']
        assert stored['stop'] == result['stop']


def test_saved_popup_continues_only_after_both_observations(popup):
    o = popup
    report = saved(o.project, o.session, dict(o.args, op='scene-click'),
                   dict(op='assert', value=1, equals=1))
    assert report['ok'] and len(report['steps']) == 2
    result = report['steps'][0]['result']
    assert result['complete'] and result['popup']['complete']
    assert o.edges == [1, 0, 1, 0]


@pytest.mark.parametrize('fault', ['ratio', 'budget', 'packet-limit', 'stale', 'key', 'bad-flag'])
def test_script_preflight_before_earlier_action(popup, fault):
    o = popup
    if fault == 'ratio': o.ratio = [16, 16]
    elif fault == 'budget': o.doc['objects'][0]['guest_ms'] = 373
    elif fault == 'packet-limit': o.doc['handlers'][0]['point'] = [50, 88]
    elif fault == 'stale': o.args['frame_id'] = 7
    elif fault == 'key': o.doc['handlers'][0]['action'] = dict(kind='press', key='enter')
    elif fault == 'bad-flag': o.args['handle_popups'] = 1
    replace(o)
    with pytest.raises(ValueError):
        o.session.script(script(canary(), dict(o.args, op='scene-click')))
    assert not o.runs and not o.writes and not o.deliveries


@pytest.mark.parametrize('fault', ['disappears', 'stuck', 'lost_scene', 'target-already',
                                   'reappears', 'driver', 'not-ready', 'unchanged-outcome'])
def test_popup_or_driver_change_prevents_hidden_second_press(popup, fault):
    o = popup
    update = o.after
    if fault == 'not-ready':
        o.doc['objects'][0]['ready'] = dict(constant=False)
        replace(o)
    if fault == 'unchanged-outcome':
        o.doc['handlers'][0]['outcome'] = o.doc['objects'][0]['outcome']
        replace(o)
    def interrupt(result):
        update(result)
        if fault == 'stuck': o.colors[2] = 0
        if fault == 'disappears' and len(o.runs) == 1: o.colors[2] = 255
        if fault == 'reappears' and len(o.runs) == 5: o.colors[2] = 0
        if len(o.runs) == 4:
            if fault == 'lost_scene': o.background = 255
            if fault == 'target-already': o.colors[3] = 255
    o.after = interrupt
    if fault == 'driver':
        cursor = o.session.observe_int33_mouse
        def changed(**kwargs):
            observation = cursor(**kwargs)
            if len(o.edges) == 2:
                o.driver = 'different'
            return observation
        o.session.observe_int33_mouse = changed
    with pytest.raises(SceneError) as error:
        o.session.scene_click(**o.args)
    result = error.value.result
    assert not result['complete'] and result['popup']['observation']
    assert o.edges == ([] if fault == 'disappears' else [1, 0])
    assert not o.session.input_state()['leases'] and not o.writes
    if fault in ('stuck', 'unchanged-outcome'):
        assert result['status'] == 'timeout'
        assert result['guest_elapsed_ns'] <= 588_000_000
    if fault == 'reappears':
        assert result['status'] == 'scene-changed' and len(o.deltas) == 2


@pytest.mark.parametrize('fault', ['stale', 'lost', 'pending', 'changed-ratio', 'uncertain',
                                   'popup-write', 'target-write', 'combined-write'])
def test_two_phase_failures_retain_the_delivered_prefix(popup, monkeypatch, fault):
    from fdisbull.scenes import SceneHandle
    o, s = popup, popup.session
    handle_store = SceneHandle._store
    def store(handle, result, *args, **options):
        completed = result.get('input') and result.get('complete')
        if completed and ((fault == 'popup-write' and result.get('handler_name'))
                          or (fault == 'target-write' and result.get('action_object') and 'popup' not in result)
                          or (fault == 'combined-write' and 'popup' in result)):
            raise OSError('receipt write refused')
        stored = handle_store(handle, result, *args, **options)
        if completed and result.get('handler_name'):
            if fault == 'stale': o.frame_id += 1
            if fault == 'pending': s._automatic_internal_pending = dict(reason='authored')
            if fault == 'changed-ratio': o.ratio = [16, 16]
        return stored
    monkeypatch.setattr(SceneHandle, '_store', store)
    advance = s._clock_advance_with_hooks
    def execute(*args, **kwargs):
        value = advance(*args, **kwargs)
        if (fault == 'lost' and len(o.runs) == 2) or (fault == 'uncertain' and len(o.runs) == 7):
            raise TimeoutError('lost acknowledgement')
        return value
    s._clock_advance_with_hooks = execute
    reply = public(o, 'debug-scene-click', **o.args)
    assert not reply['ok']
    result = reply['error']['result']
    assert result['status'] == 'unavailable' and not result['complete']
    assert result['popup']['input_attempted'] and not o.writes
    if fault in ('lost', 'popup-write'):
        assert result['input'] is None
        assert result['popup']['receipt']['input'] is not None
        assert not result['popup']['complete']
    else:
        assert result['popup']['complete'] and result['popup']['observation']
    if fault in ('pending', 'stale', 'changed-ratio'):
        assert len(o.runs) == 4
        assert not o.closed and o.edges == [1, 0]
    else:
        assert o.closed and s.vm._fdisbull_control_quarantine
        length = {'lost': 1, 'popup-write': 2, 'uncertain': 3, 'target-write': 4, 'combined-write': 4}
        assert o.edges == [1, 0, 1, 0][:length[fault]]


def test_popup_postcondition_must_outlive_the_modal_and_target_readiness(popup):
    o = popup
    # The dialog remains visible for two independent polls after release.
    update = o.after
    def later(run):
        update(run)
        if len(o.runs) < 6:
            o.colors[2] = 0
    o.after = later
    result = o.session.scene_click(**o.args)
    assert result['popup']['guest_elapsed_ns'] == 182_000_000
    assert result['guest_elapsed_ns'] == 394_000_000
    assert o.edges == [1, 0, 1, 0] and not o.writes
    dismissal = o.project.debug_scene_observation(result['popup']['observation'])['result']
    assert [p['matched'] for p in dismissal['polls']] == [False, False, True]


def test_no_dialog_script_rejects_true_initial_object_outcome_before_any_effect(popup):
    o = popup
    o.colors.update({2: 255, 3: 255})
    with pytest.raises(ValueError):
        o.session.script(script(canary(), dict(o.args, op='scene-click')))
    assert not o.runs and not o.writes and not o.deliveries


@pytest.mark.parametrize('case', ['popup-right', 'target-right', 'both-left', 'both-right'])
@pytest.mark.parametrize('phase', ['press', 'release'])
def test_script_checks_both_planned_button_counters_before_popup(popup, case, phase):
    o = popup
    o.doc['handlers'][0]['action']['button'] = 'right' if case in ('popup-right', 'both-right') else 'left'
    o.doc['objects'][0]['action']['button'] = 'right' if case in ('target-right', 'both-right') else 'left'
    replace(o)
    original = o.session.observe_int33_mouse

    def observe(**kwargs):
        value = original(**kwargs)
        for counters in value['button_edges'].values():
            counters['right'] = dict(count=0, last_position=[0, 0])
        button = 'left' if case == 'both-left' else 'right'
        value['button_edges'][phase][button]['count'] = 0xfffe if case.startswith('both') else 0xffff
        return value

    o.session.observe_int33_mouse = observe
    with pytest.raises(ValueError, match='room in the driver edge counters'):
        o.session.script(script(canary(), dict(o.args, op='scene-click')))
    assert not o.runs and not o.writes and not o.deliveries and not o.edges
