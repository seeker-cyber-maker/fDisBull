"""QEMU-specific Z admission without starting a virtual machine."""
import json
from types import SimpleNamespace

import pytest

from fdisbull.z_qemu import launch_options
from test_z_controller import make_controller
from test_z_portable_session import request, success
from test_z_session_exchange import op


@pytest.fixture
def owner(tmp_path):
    ctl, _, _, session = make_controller(tmp_path, 'ACTIONS = {}')
    from fdisbull.qemu_clock import VIRTUAL_CLOCK_COMMANDS, machine_clock_configuration
    session.vm = SimpleNamespace(qmp_commands=VIRTUAL_CLOCK_COMMANDS, qmp=object(),
        machine_configuration=dict(cpus=1, clock_profile=machine_clock_configuration('virtual', 1)))
    session.project = SimpleNamespace(db=SimpleNamespace(in_transaction=False))
    session.session_id = 'machine-owner'
    session.metadata = dict(backend='qemu-dos')
    session.capabilities = dict(screenshot=True, virtual_keyboard_press=True, physical_input=True,
                                virtual_clock_budget=True, dos_run_guest_ms=True, save_states=False)
    session._input_schedule_bound = lambda: False
    session.input_state = lambda: dict(run=session.run_id, session_id='queue-owner', valid=True)
    def timed_run(*, guest_ms, timeout_ms, stop_on_hook):
        from fdisbull.qemu_dos_run import _duration_result
        advance = session._clock_advance_with_hooks if stop_on_hook else session.clock_advance
        native = advance(guest_ms * 1_000_000, timeout_ms=timeout_ms)
        return _duration_result(native, session.run_id, guest_ms, None)

    session.run = timed_run
    return ctl, session


@pytest.mark.parametrize('options', [
    {'dos_mcopy': 'mcopy'}, {'dos_arguments': 'x'}, {'qemu_transport': 'pipe'},
    {'qemu_firmware': 'firmware'}, {'qemu_clock': 'virtual'}, {'qemu_checkpoint_tool': 'img'},
    {'freedos_runtime': 'dos'}, {'boot_timeout_ms': 5000},
])
def test_qemu_options_wait_for_project_format_and_reject_explicit_legacy_or_rust(options):
    assert launch_options(dict(backend=None, **options)) == options
    for backend in ('dosbox', 'rust-dos'):
        with pytest.raises(ValueError, match='requires --backend qemu-dos'):
            launch_options(dict(backend=backend, **options))


def test_explicit_qemu_still_requires_an_image_or_runtime():
    with pytest.raises(ValueError, match='dos-boot-image'):
        launch_options(dict(backend='qemu-dos'))


@pytest.mark.parametrize('suffix', [
    op('run', guest_ms=60001), op('run', guest_ms=True), op('run', guest_ms=42),
    op('run', guest_ms=500, timeout_ms=0), op('run', guest_ms=500, fast_forward=0),
    op('session-press', key='b'), op('session-press', key='not-a-key'),
    op('session-save', slot='A'), op('session-click', x=0, y=0),
    op('frame', grid=1), op('frame', invalid=True), op('frame', output=23),
    op('frame', grid=16, boxes=[{'label': 'invalid', 'rect': [-1, 0, 1, 2]}]),
    op('sample-contexts'), op('capture-native-call'), op('invoke-native'),
    op('call', method='execution.continue'), op('call', method='memory.read', params={'length': 1}),
    op('call', method='session.status', params={'session_id': 'other'}),
])
def test_invalid_suffix_cannot_arm_a_prefix(owner, suffix):
    ctl, session = owner
    steps = [op('session-press', key='q'), suffix]
    response = request(ctl, 'capture-action', name='invalid', steps=steps, execute=True)
    assert not response['ok'] and not session.calls and not ctl.recipes_path.exists()


@pytest.mark.parametrize('params', [{}, dict(probes=0), dict(guest_ms=False), dict(timeout_ms=60001),
                                    dict(linear_bytes=65), dict(fast_forward=True)])
def test_available_sampling_is_checked_before_an_input_prefix(owner, params):
    ctl, session = owner
    session.capabilities.update(source_trace_clock=True, dos_process_observation=True)
    assert 'sample-contexts' in success(ctl, 'list')['builtins']
    steps = [op('session-press', key='q'), op('sample-contexts', **params)]
    result = request(ctl, 'capture-action', name='invalid', steps=steps, execute=True)
    assert not result['ok'] and not session.calls and not ctl.recipes_path.exists()


@pytest.mark.parametrize('conflict', ['hook', 'pending', 'save', 'clock'])
def test_known_timed_run_conflict_cannot_arm_a_recipe_prefix(owner, conflict):
    ctl, session = owner
    if conflict == 'hook':
        session._qemu_hooks = {'operator': {}}
    elif conflict == 'pending':
        session._qemu_hook_pending = 'operator'
    elif conflict == 'save':
        session._dos_save_witness = dict(safe_stop=True)
    else:
        session.vm._clock_sync = dict(state='running')
    steps = [op('session-press', key='q'), op('run', guest_ms=500, stop_on_hook=conflict == 'pending')]
    response = request(ctl, 'capture-action', name='busy', steps=steps, execute=True)
    assert not response['ok'] and not session.calls and not ctl.recipes_path.exists()


def test_queued_clock_stop_does_not_complete_work_or_arm_a_recipe_suffix(owner):
    ctl, session = owner

    def advance(ns, *, timeout_ms):
        session.calls.append(('advance', ns))
        return dict(outcome='breakpoint', timed_out=False, breakpoints=['stop-here'],
                    clock_budget=dict(deadline_reached=False, elapsed_ns=22,
                                      clock_domain='QEMU_CLOCK_VIRTUAL'))

    session.clock_advance = advance
    ctl.ctx.work_queue('add', id='tick', operation=op('run', guest_ms=500))
    steps = [op('run-work', id='tick'), op('session-press', key='a')]
    success(ctl, 'capture-action', name='queued', steps=steps)
    reply = request(ctl, 'queued')
    assert not reply['ok'] and session.calls == [('advance', 500000000)]
    assert reply['interrupted_run']['breakpoints'] == ['stop-here']
    assert ctl.ctx._work_queue().snapshot()['tasks']['tick']['status'] == 'failed'
    assert success(ctl, 'run-work')['status'] == 'no_ready_work'


def test_controller_release_is_explicit_and_not_a_recipe_step(owner):
    ctl, session = owner
    listing = success(ctl, 'list')
    assert 'session-release' in listing['builtins']
    assert set(listing['builtin_parameters']['session-release']['optional']) == {'key', 'modifiers', 'button'}
    steps = [op('session-press', key='a'), op('session-release', key='a')]
    assert not request(ctl, 'capture-action', name='drop', steps=steps, execute=True)['ok']
    assert not session.calls and not ctl.recipes_path.exists()


@pytest.mark.parametrize('change', [
    {'delivery': None}, {'delivery': 'queued'}, {'button': 'middle'}, {'timeout_ms': True},
    {'hold_ms': 0}, {'x': 320}, {'cell_grid': [3, 2]}, {'placement': 'dosbox'},
])
def test_mouse_recipes_need_explicit_valid_delivery_before_earlier_input(owner, change):
    ctl, session = owner
    session.capabilities.update(scene_click=True, video_frame_control=True)
    params = dict(x=1, y=1, cell_grid=[320, 200], delivery='observed-int33')
    params.update(change)
    invalid = [op('session-press', key='a'), op('run', guest_ms=400), op('session-click', **params)]
    result = request(ctl, 'capture-action', name='invalid', steps=invalid, execute=True)
    assert not result['ok'] and not session.calls
    assert not ctl.recipes_path.exists()


@pytest.mark.parametrize('fault', [None, 'target', 'session', 'frame', 'hold', 'release', 'replacement'])
def test_controller_mouse_completion_needs_a_bound_frame_and_two_observed_edges(owner, fault):
    ctl, session = owner
    session.capabilities.update(scene_click=True, video_frame_control=True)
    listing = success(ctl, 'list')
    assert 'delivery' in listing['builtin_parameters']['session-click']['required']

    def capture(x, y, **params):
        session.calls.append((x, y, params['delivery']))
        if fault == 'replacement':
            session.vm = SimpleNamespace(qmp_commands=set())
        metadata = dict(width=320, height=200, frame_id=9 if fault == 'frame' else 8,
                        mode_id=2, session_id='older' if fault == 'session' else 'raster-owner')
        return dict(run=session.run_id, delivery='observed-int33', complete=True, outcome='completed',
                    next_action=None, x=x, y=y, effect='press_and_release_observed',
                    mode_id=2, frame_id=8, frame_phase='before_observed_input',
                    source=dict(session_id='raster-owner', frame_id=8, mode_id=2),
                    frame=dict(artifact='picture', name=params['name'], sha256='0' * 64, metadata=metadata),
                    target=[2 * x, y], target_landing=dict(position=[0, 0] if fault == 'target' else [2 * x, y]),
                    click=dict(verified_hold_ns=1 if fault == 'hold' else 80_000_000, button='left',
                               press=dict(observed_edge_at_target=True),
                               release=dict(observed_edge_at_target=fault != 'release')))

    session.click_frame = capture
    result = request(ctl, 'session-click', x=3, y=2, cell_grid=[40, 25], delivery='observed-int33')
    assert session.calls == [(28, 20, 'observed-int33')]
    assert result['ok'] is (fault is None)
    if fault:
        assert 'unconfirmed_click' in result
    else:
        assert result['result']['position'] == [56, 20]
        assert result['result']['click']['guest_consumed'] is None


def test_controller_plan_keeps_game_and_reference_selection_separate():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    plan = json.loads((root / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    native = plan['test_sets']['z-controller-native']
    paired = plan['test_sets']['z-controller-paired']
    profiles = plan['environment_profiles']
    assert profiles[native['environment_profile']]['extends'] == ['independent-games']
    assert 'NASM' in profiles[native['environment_profile']]['inputs']
    assert profiles[native['environment_profile']]['require'] == {'FDISBULL_REQUIRE_QEMU_Z': '1'}
    assert profiles[paired['environment_profile']]['extends'] == ['paired-dos']
    assert profiles[paired['environment_profile']]['require'] == {'FDISBULL_REQUIRE_PAIRED_Z': '1'}
    assert '--require-native' not in native['argv'] and '--require-qemu-games' in native['argv']
    assert '--require-native' in paired['argv'] and '--require-qemu-games' not in paired['argv']
    assert '--maxfail=1' in native['argv'] and '--maxfail=1' in paired['argv']
    assert [arg for arg in native['argv'] if arg.startswith('tests/')] == [
        'tests/test_qemu_z_controller_native.py', 'tests/test_qemu_z_samples_native.py']
    assert [arg for arg in paired['argv'] if arg.startswith('tests/')] == [
        'tests/test_qemu_z_recipe_paired_native.py']
    group = next(row for row in plan['work_groups'] if row['id'] == 'remote-consumers')
    assert {'z-controller-host', 'z-controller-native', 'z-controller-mouse',
            'z-controller-paired'} <= set(group['existing_test_sets'])
    assert group['qualification'] == ('qualified' if group.get('review_sha256') else 'unqualified')


def test_stored_actions_hide_an_unavailable_dependency_before_execution(owner):
    ctl, session = owner
    success(ctl, 'capture-action', name='key', steps=[op('session-press', key='q')])
    success(ctl, 'capture-action', name='outer', steps=[op('session-press', key='a'), op('key')])
    assert not request(ctl, 'outer')['ok'] and not session.calls
    session.capabilities['virtual_keyboard_press'] = False
    listing = success(ctl, 'list')
    assert 'session-press' in listing['unavailable_builtins']
    assert set(listing['unavailable_actions']) == {'key', 'outer'}
    assert 'session-save' in listing['unavailable_builtins']
    assert 'session-status' in listing['builtins']
    assert not request(ctl, 'outer')['ok'] and not session.calls


@pytest.mark.parametrize('fault', [None, 'queue', 'machine', 'run', 'replaced', 'uncertain'])
def test_queued_chord_has_a_distinct_input_owner_and_no_retry(owner, fault):
    ctl, session = owner

    def call(method, params):
        session.calls.append((method, params))
        if fault == 'uncertain':
            raise TimeoutError('arm unconfirmed')
        if fault == 'replaced':
            session.vm = SimpleNamespace(qmp_commands=set())
        edge = dict(run='other' if fault == 'run' else session.run_id, context='machine',
                    session_id='other' if fault == 'queue' else 'queue-owner', state='armed',
                    edge_count=4, press=dict(key='q', modifiers=['shift'], dispatched_count=0,
                                             undispatched_count=4))
        return dict(session_id='other' if fault == 'machine' else 'machine-owner',
                    accepted=True, state_revision=2, delivery='queued',
                    native_result=edge, keyboard=dict(pending_events=4, owned_keys=0))

    session.call = call
    result = request(ctl, 'session-press', key='q', modifiers=['shift'])
    assert result['ok'] is (fault is None), result
    assert session.calls == [('input.keyboard.press',
                              dict(session_id='machine-owner', key='q', modifiers='shift'))]
    if fault is None:
        receipt = result['result']
        assert receipt['guest_consumed'] is None and receipt['schedule']['dispatched_count'] == 0
        assert receipt['delivery'] == 'queued' and 'queue-owner' not in json.dumps(receipt)


def test_short_run_after_armed_key_leaves_the_original_queue_untouched(owner):
    ctl, session = owner
    session.input_state = lambda: dict(run=session.run_id, session_id='queue-owner', valid=True,
        schedule=dict(state='armed', press=dict(steps=[dict(delay_ns=2_000_000), dict(delay_ns=40_000_000)])))
    session.clock_advance = lambda *a, **k: pytest.fail('must not advance')
    reply = request(ctl, 'run', guest_ms=40)
    assert not reply['ok'] and 'too short' in reply['error']['message'] and not session.calls


@pytest.mark.parametrize('interruption', ['breakpoint', 'timeout', 'overlap', 'cancelled', 'hook', 'layer', 'save'])
def test_competing_stop_or_unfinished_delivery_does_not_dispatch_recipe_tail(owner, interruption):
    ctl, session = owner

    def advance(ns, *, timeout_ms):
        session.calls.append((ns, timeout_ms))
        why = 'breakpoint' if interruption == 'breakpoint' else 'stopped'
        result = dict(outcome=why, timed_out=interruption == 'timeout',
                      session=dict(state='stopped', stop_reason=dict(
                          kind=why, breakpoint_ids=[], native_reply='T02thread:01;')),
                      clock_budget=dict(deadline_reached=True, elapsed_ns=ns,
                                        clock_domain='QEMU_CLOCK_VIRTUAL'))
        if interruption == 'overlap':
            result['session']['stop_reason']['breakpoint_ids'] = ['competing']
        if interruption == 'cancelled':
            result['input_delivery'] = dict(run=session.run_id, session_id='queue-owner',
                context='machine', state='cancelled', requires_resolution=True)
        if interruption == 'hook':
            result['hook_hits'] = ['hook']
        if interruption in ('layer', 'save'):
            result['layer_conflict' if interruption == 'layer' else 'save_boundary_conflict'] = True
        return result

    session._clock_advance_with_hooks = advance
    steps = [op('run', guest_ms=500, stop_on_hook=True), op('session-press', key='z')]
    success(ctl, 'capture-action', name='stop', steps=steps)
    result = request(ctl, 'stop')
    assert not result['ok'] and session.calls == [(500_000_000, 10000)]
    progress = result['recipe_progress'][0]
    assert progress['active_step'] == 0
    row, = progress['completed_steps']
    assert row['deadline_reached']
    if interruption == 'cancelled':
        assert row['outcome'] == 'input_interrupted' and row['input_delivery']['requires_resolution']
    else:
        assert row['outcome'] == row['native_outcome'] != 'guest_time'
