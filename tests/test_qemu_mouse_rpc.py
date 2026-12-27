"""Use the selected DOS process peer and a controlled live-driver observation."""
from copy import deepcopy

import pytest

from fdisbull.dosbox_rpc import DebuggerError
from fdisbull.qemu_mouse_rpc import METHODS
from test_qemu_dos_async_resume import owned


def action(session, operation, **params):
    selected = dict(session_id=session.session_id, mode_id=3, frame_id=17)
    selected.update(params)
    return session.call('input.mouse.' + operation, selected)


@pytest.fixture
def mouse(owned, monkeypatch):
    session = owned.session
    owned.vm.qmp_commands = frozenset({'input-send-event'})
    owned.vm.machine_configuration['boot_device'] = 'floppy'
    session.capabilities.update(physical_input=True, video_frame_state_observe=True)
    session._checkpoint_epoch = 0
    owned.sample = dict(complete=True, runtime_epoch=session._runtime_epoch, checkpoint_epoch=0,
                        run=session.run_id, position=[318, 88], raw_position=[318, 88], buttons=0,
                        minimum=[96, 50], maximum=[400, 130], mickeys_per_eight_units=[8, 16],
                        sensitivity_coefficients=[256, 256], position_remainders=[0, 0],
                        raster=dict(stream='source-raster', mode_id=3, frame_id=17,
                                    session_id=session.session_id))
    owned.observations = []
    def observe(**selector):
        owned.observations.append(selector)
        assert not set(selector) - {'stream', 'frame_id', 'timeout_ms'}
        if 'stream' in selector or 'frame_id' in selector:
            assert selector['stream'] == 'source-raster' and selector['frame_id'] == 17
        return deepcopy(owned.sample)
    monkeypatch.setattr(session, 'observe_int33_mouse', observe)
    return owned


def test_stopped_motion_queues_relative_counts_and_claims_no_landing(mouse):
    s = mouse.session
    assert s.call('agent.capabilities')['input']['mouse_rpc'] == list(METHODS)
    initial = s.call('input.mouse.state')
    assert initial['mouse']['source_pixel'] == [159, 88] and initial['mouse']['x'] == 318
    result = action(s, 'move', x=159, y=88)
    assert result['delivery'] == 'already_at_target' and not result['pending_edges']
    result = action(s, 'move', x=160, y=90)
    assert result['accepted'] and result['delivery'] == 'queued'
    assert result['native_result']['counts'] == [2, 4]
    assert result['pending_edges'] == 2 and result['guest_consumed'] is None
    assert result['mouse'] == initial['mouse']
    with pytest.raises(ValueError, match='neutral'):
        action(s, 'button', button='left', pressed=True)
    assert s.input_state()['pending_edges'] == 2 and not s.input_state()['leases']


@pytest.mark.parametrize(('button', 'bit'), [('left', 1), ('right', 2)])
def test_button_driver_state_and_queue_are_distinct(mouse, button, bit):
    s = mouse.session
    result = action(s, 'button', button=button, pressed=True)
    assert result['mouse']['buttons'] == result['mouse']['owned_buttons'] == 0
    assert result['pending_edges'] == 1 and not result['mouse']['release_pending']
    with pytest.raises(ValueError, match='dispatched'):
        action(s, 'button', button=button, pressed=False)
    state = s._input_storage()
    s._input_mark_dispatched(state, state['pending'][:], 'qmp_accepted')
    pressed = s.call('input.mouse.state')['mouse']
    assert pressed['owned_buttons'] == bit and pressed['buttons'] == 0
    mouse.sample['buttons'] = bit
    release = action(s, 'button', button=button, pressed=False)
    assert release['mouse']['buttons'] == release['mouse']['pending_release_buttons'] == bit
    with pytest.raises(ValueError):
        action(s, 'button', button=button, pressed=False)
    s._input_mark_dispatched(state, state['pending'][:], 'qmp_accepted')
    mouse.sample['buttons'] = 0
    result = s.call('input.mouse.state')
    assert result['mouse']['owned_buttons'] == 0 and not result['mouse']['release_pending']


@pytest.mark.parametrize(('method', 'params'), [
    ('move', dict(x=True, y=88)), ('move', dict(x=320, y=88)), ('move', dict(x=155, y=200)),
    ('move', dict(x=160, y=90, mode_id=False)), ('move', dict(x=160, y=90, frame_id=0)),
    ('move', dict(x=160, y=90, session_id='other')), ('move', dict(x=160, y=90, dx=2)),
    ('button', dict(pressed=1)), ('button', dict(pressed=True, button='middle')),
    ('button', dict(pressed=False, lease='foreign')), ('button', dict(pressed=True, frame_id=None)),
    ('button', dict(x=11, y=22, pressed=True)), ('state', dict(x=10)),
])
def test_unsupported_requests_are_rejected_before_observation(mouse, method, params):
    with pytest.raises(ValueError):
        action(mouse.session, method, **params)
    assert not mouse.observations and not mouse.peer.commands


@pytest.mark.parametrize('case', ['mode', 'frame', 'owner', 'changed-epoch', 'foreign-session',
                                   'wrong-run', 'unverified', 'outside', 'too-far', 'physical', 'profile'])
def test_stale_or_unverified_motion_keeps_queue_empty(mouse, case):
    s = mouse.session
    args = dict(x=160, y=90)
    if case == 'mode':
        args['mode_id'] = 4
    elif case == 'frame':
        args['frame_id'] = 16
    elif case == 'owner':
        mouse.sample['runtime_epoch'] = 'old'
    elif case == 'changed-epoch':
        mouse.sample['checkpoint_epoch'] = 1
    elif case == 'wrong-run':
        mouse.sample['run'] = 'old-run'
    elif case == 'foreign-session':
        mouse.sample['raster']['session_id'] = 'old-session'
    elif case == 'unverified':
        mouse.sample['complete'] = False
    elif case == 'outside':
        args['x'] = 230
    elif case == 'too-far':
        args['x'] = 170
    elif case == 'physical':
        s.capabilities['physical_input'] = False
    else:
        mouse.vm.machine_configuration['boot_device'] = 'disk'
    with pytest.raises(ValueError):
        action(s, 'move', **args)
    assert not s.input_state()['pending_edges'] and not s.input_state()['leases']
    assert not mouse.closed


def test_rpc_cannot_release_a_direct_hold_or_a_different_epoch(mouse):
    s = mouse.session
    s.mouse_button_down('left')
    state = s._input_storage()
    s._input_mark_dispatched(state, state['pending'][:], 'qmp_accepted')
    with pytest.raises(ValueError, match='No matching'):
        action(s, 'button', pressed=False)
    assert not state['pending'] and len(state['leases']) == 1
    state['dos_mouse_buttons'] = {'left': ('prior', next(iter(state['leases'])))}
    with pytest.raises(ValueError, match='No matching'):
        action(s, 'button', pressed=False)
    assert not state['pending'] and len(state['leases']) == 1


def test_late_owner_change_does_not_replay(mouse, monkeypatch):
    s = mouse.session
    original = s.mouse_move_int33
    queued = []
    def move(*args, **kwargs):
        queued.append(original(*args, **kwargs))
        mouse.peer.socket = object()
        return queued[-1]
    monkeypatch.setattr(s, 'mouse_move_int33', move)
    with pytest.raises(DebuggerError, match='owner'):
        action(s, 'move', x=160, y=90)
    assert len(queued) == 1 and mouse.closed == [True]
    assert not mouse.vm._physical_input['valid']


@pytest.mark.parametrize(('start', 'goal', 'packet', 'predicted'), [
    ([318, 88], (190, 106), [4, 4], [322, 90]),
    ([319, 88], (140, 75), [-4, -4], [314, 86]),
    ([319, 88], (159, 106), [0, 4], [318, 90]),
    ([319, 88], (160, 70), [1, -4], [320, 86]),
    ([319, 88], (157, 88), [-4, 0], [314, 88]),
    ([318, 88], (140, 89), [-4, 2], [314, 89]),
])
def test_step_toward_uses_one_unaccelerated_packet_without_running(mouse, start, goal, packet, predicted):
    s = mouse.session
    mouse.sample['raw_position'] = start
    assert s.call('agent.capabilities')['input']['mouse_step_toward'] is True
    with pytest.raises(ValueError, match='at most four'):
        action(s, 'move', x=goal[0], y=goal[1])
    assert not s.input_state()['pending_edges']
    result = action(s, 'move', x=goal[0], y=goal[1], step_toward=True)
    native = result['native_result']
    assert native['source_target'] == list(goal)
    assert native['counts'] == packet and native['partial_packet']
    assert native['expected_position'] == predicted
    assert native['expected_source_pixel'] == [predicted[0] // 2, predicted[1]]
    assert result['mouse']['source_pixel'] == [159, 88]
    assert result['guest_consumed'] is native['guest_consumed'] is None
    assert result['pending_edges'] == sum(bool(n) for n in packet)
    with pytest.raises(ValueError, match='neutral'):
        action(s, 'move', x=goal[0], y=goal[1], step_toward=True)
    assert s.input_state()['pending_edges'] == result['pending_edges']
    assert all(name == 'query-status' for name, *_ in mouse.peer.commands)


def test_step_toward_reports_a_noop_and_rejects_the_final_clipped_destination(mouse):
    s = mouse.session
    result = action(s, 'move', x=159, y=88, step_toward=True)
    assert result['delivery'] == 'already_at_target'
    native = result['native_result']
    assert not native['partial_packet'] and native['counts'] is None
    assert native['expected_position'] == [318, 88]
    with pytest.raises(ValueError, match='clip range'):
        action(s, 'move', x=201, y=88, step_toward=True)
    with pytest.raises(ValueError, match='STALE_FRAME'):
        action(s, 'move', x=180, y=88, frame_id=13, step_toward=True)
    mouse.sample['position_remainders'] = [0, 1]
    with pytest.raises(ValueError, match='rounding'):
        action(s, 'move', x=180, y=88, step_toward=True)
    assert not s.input_state()['pending_edges'] and all(name == 'query-status' for name, *_ in mouse.peer.commands)


@pytest.mark.parametrize('bad', [1, 0, None, 'yes', {}, []])
def test_step_toward_requires_an_explicit_boolean_before_observation(mouse, bad):
    with pytest.raises(ValueError, match='boolean'):
        action(mouse.session, 'move', x=178, y=90, step_toward=bad)
    with pytest.raises(ValueError, match='boolean'):
        mouse.session.mouse_move_int33(178, 90, stream='source-raster', frame_id=17, step_toward=bad)
    assert not mouse.observations and all(name == 'query-status' for name, *_ in mouse.peer.commands)


def _script(*steps):
    return dict(format='fdisbull-script-1', backend='qemu-dos', steps=list(steps))


def _public(s, method, **options):
    from fdisbull.cli import respond
    from fdisbull.debugger import DebugWorkspace
    workspace = DebugWorkspace()
    workspace.sessions[s.run_id] = s
    try:
        params = dict(project=str(s.project.path), run=s.run_id, **options)
        return respond(dict(id=1, method=method, params=params), debugger=workspace)
    finally:
        workspace.sessions.clear()


def test_int33_json_uses_the_same_live_session_and_exposes_packet_readback(mouse):
    from fdisbull.cli import METHODS as commands

    s = mouse.session
    assert 'debug-mouse-observe-int33' in commands and 'step_toward' in commands['debug-mouse-move-int33']
    before = _public(s, 'debug-mouse-observe-int33')
    assert before['ok'] and before['result'] == mouse.sample, before
    raster = before['result']['raster']
    result = _public(s, 'debug-mouse-move-int33', stream=raster['stream'], frame_id=raster['frame_id'],
                     x=129, y=90, step_toward=True)
    assert result['ok'] and result['result']['counts'] == [-4, 4], result
    assert result['result']['expected_source_pixel'] == [157, 90]
    assert all(name == 'query-status' for name, *_ in mouse.peer.commands)


def test_int33_script_uses_observed_identity_and_preserves_the_outer_timeout(mouse):
    from fdisbull.debug_script import execute_script, validate_script

    s = mouse.session
    script = _script({'op': 'mouse.observe-int33', 'as': 'prior'},
                     dict(op='mouse.move-int33', x=129, y=90, step_toward=True,
                          stream='$prior.raster.stream', frame_id='$prior.raster.frame_id'))
    assert validate_script(script) == script['steps']
    result = execute_script(s, script, timeout_ms=450)
    assert result['ok'] and result['completed_steps'] == 2, result['error']
    assert result['steps'][1]['result']['counts'] == [-4, 4]
    assert all(0 < call['timeout_ms'] <= 450 for call in mouse.observations)
    assert s.input_state()['pending_edges'] == 2 and all(name == 'query-status' for name, *_ in mouse.peer.commands)


@pytest.mark.parametrize('bad', [dict(x=320), dict(y=True), dict(frame_id=0),
                                 dict(stream=None), dict(step_toward=1), dict(timeout_ms=0), dict(foo=1)])
def test_int33_script_refuses_invalid_mixed_literals_before_earlier_effects(mouse, bad):
    from fdisbull.debug_script import execute_script, validate_script

    step = dict(op='mouse.move-int33', x='$p.x', y='$p.y', frame_id='$p.frame', stream='$p.stream')
    step.update(bad)
    script = _script(dict(op='mouse.button-down', button='left'), step)
    error = TypeError if 'foo' in bad else ValueError
    with pytest.raises(error):
        validate_script(script)
    with pytest.raises(error):
        execute_script(mouse.session, script)
    assert not mouse.observations and all(name == 'query-status' for name, *_ in mouse.peer.commands)
    assert not mouse.session.input_state()['pending_edges']


def test_int33_selectors_never_infer_driver_access_on_another_profile(mouse):
    from fdisbull.debug_script import validate_script

    s = mouse.session
    mouse.vm.machine_configuration['boot_device'] = 'ide'
    assert not s.call('agent.capabilities')['input']['mouse_step_toward']
    assert not _public(s, 'debug-mouse-observe-int33')['ok']
    args = dict(x=160, y=88, stream='source-raster', frame_id=17)
    assert not _public(s, 'debug-mouse-move-int33', **args)['ok']
    for step in (dict(op='mouse.observe-int33'), dict(op='mouse.move-int33', **args)):
        script = _script(step)
        with pytest.raises(ValueError):
            validate_script(script, session=s)
        with pytest.raises(ValueError):
            validate_script(dict(script, backend='qemu-machine'))
    assert not mouse.observations and all(name == 'query-status' for name, *_ in mouse.peer.commands)

def test_failed_passive_observation_script_does_not_close_or_release_a_prior_button(mouse):
    from fdisbull.debug_script import execute_script

    s = mouse.session
    lease = s.mouse_button_down('left')['lease']
    state = s._input_storage()
    s._input_mark_dispatched(state, state['pending'][:], 'qmp_accepted')
    prior = deepcopy(state['leases'][lease])
    script = _script(dict(op='mouse.observe-int33'),
                     dict(op='assert', value=1, equals=2))
    report = execute_script(s, script)
    assert not report['ok'] and report['completed_steps'] == 1
    assert not mouse.closed and not state['pending']
    assert state['leases'] == {lease: prior}


def test_movement_reference_cannot_enable_partial_travel_with_a_nonboolean(mouse):
    from fdisbull.debug_script import execute_script

    step = dict(op='mouse.move-int33', x=140, y=72, step_toward='$p.flag',
                frame_id=17, stream='source-raster')
    result = execute_script(mouse.session, _script(step), bindings={'p': {'flag': 1}})
    assert not result['ok'] and result['completed_steps'] == 0
    assert 'boolean' in result['error']['message']
    assert not mouse.observations and not mouse.closed
    assert not mouse.session.input_state()['pending_edges']


def test_direct_packet_to_near_pixel_is_not_limited(mouse):
    result = mouse.session.mouse_move_int33(160, 89, stream='source-raster',
                                            frame_id=17, step_toward=True)
    assert result['counts'] == [2, 2]
    assert not result['partial_packet']
    assert result['expected_position'] == result['target'] == [320, 89]
    assert result['guest_consumed'] is None


def _click_sample(mouse, monkeypatch, *, at_target=False):
    if at_target:
        mouse.sample.update(position=[320, 90], raw_position=[320, 90])
    edges = {phase: {button: dict(count=0, last_position=[0, 0]) for button in ('left', 'right', 'middle')}
             for phase in ('press', 'release')}
    mouse.sample.update(button_edges=edges, driver='fixture', driver_mickeys=[0, 0],
                        clock=dict(epoch=1, virtual_ns=0))

    def observe(**params):
        mouse.observations.append(params)
        return deepcopy(mouse.sample)

    def unexpected(*args, **kwargs):
        pytest.fail('Unadmitted click reached capture, motion, clock, or button dispatch')

    monkeypatch.setattr(mouse.session, 'observe_int33_mouse', observe)
    for method in ('capture_video_frame', 'mouse_move_relative', '_clock_advance_with_hooks',
                   'mouse_button_down', 'mouse_button_up'):
        monkeypatch.setattr(mouse.session, method, unexpected)
    return dict(x=160, y=90, delivery='observed-int33', session_id=mouse.session.session_id,
                mode_id=3, frame_id=17)


@pytest.mark.parametrize('api', ['click', 'click_frame', 'input.mouse.click'])
@pytest.mark.parametrize('button', ['left', 'right'])
@pytest.mark.parametrize('phase', ['press', 'release'])
def test_selected_button_needs_both_counters_before_motion_or_capture(mouse, monkeypatch, api, button, phase):
    params = _click_sample(mouse, monkeypatch)
    params['button'] = button
    mouse.sample['button_edges'][phase][button]['count'] = 0xffff
    original = mouse.session.input_state()
    with pytest.raises(ValueError, match='driver edge counters'):
        if api == 'input.mouse.click':
            mouse.session.call(api, params)
        else:
            getattr(mouse.session, api)(**params)
    assert len(mouse.observations) == 1 and mouse.session.input_state() == original and not mouse.closed


@pytest.mark.parametrize('phase', ['press', 'release'])
def test_landing_rechecks_selected_button_counters_before_press(mouse, monkeypatch, phase):
    params = _click_sample(mouse, monkeypatch, at_target=True)
    mouse.sample['button_edges'][phase]['right']['count'] = 0xffff
    mouse.sample['button_edges'][phase]['left']['count'] = 0xfffe
    observe = mouse.session.observe_int33_mouse

    def changed(**kwargs):
        snapshot = observe(**kwargs)
        if len(mouse.observations) == 2:
            snapshot['button_edges'][phase]['left']['count'] = 0xffff
        return snapshot

    monkeypatch.setattr(mouse.session, 'observe_int33_mouse', changed)
    with pytest.raises(ValueError, match='driver edge counters'):
        mouse.session.click(**params)
    assert len(mouse.observations) == 2
    current = mouse.session.input_state()
    assert not current['pending_edges'] and not current['leases'] and not mouse.closed


@pytest.mark.parametrize('count', [None, True, -1, 65536, '1', 'missing'])
def test_unknown_or_invalid_edge_capacity_cannot_activate_mouse(mouse, monkeypatch, count):
    params = _click_sample(mouse, monkeypatch)
    if count == 'missing':
        mouse.sample['button_edges'].pop('release')
    else:
        mouse.sample['button_edges']['release']['left']['count'] = count
    initial = mouse.session.input_state()
    with pytest.raises(ValueError, match='driver edge counters'):
        mouse.session.click_frame(**params)
    assert len(mouse.observations) == 1 and mouse.session.input_state() == initial
