"""Drive the original Snake MZ through its own INT 33h polling loop."""
from hashlib import sha256
import json
import os
import struct

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import digest
from support.qemu_dos_mouse_fixture import CTMOUSE_SHA256, prepare_mouse_disk
from test_qemu_clock_budget_native import clock_disk, clock_runtime
from test_qemu_dos_mouse_native import mouse_inputs
from test_qemu_dos_mouse_coordinate_native import _settle_boot_events
from test_qemu_dos_process_native import launch_options
from test_qemu_dos_workloads_native import (
    SNAKE, SNAKE_SHA, _advance, _base, _exit, _physical, _press, _read, _snake_state,
)

# Snake clips the horizontal INT 33h range to 319 in Mode 13h. It compares
# CX directly to its UI coordinates. DOSBox-X uses the clipped range. The
# native driver still reports two CX units per raster pixel. Compare game
# coordinates and confirm consumption in Snake's own polling loop.
_STEP = (288, 152)
_UP = (288, 50)
_RESET = (288, 178)


def _sample(debug, qemu):
    # SNAKE.MAP places DGROUP at paragraph 7Ah. Public words begin at
    # 04B0h. The source places last_tick and the last BX/CX/DX after them.
    data = _read(debug, 0x7a0 + 0x4b0, 36, qemu=qemu)
    values = struct.unpack('<18H', data)
    assert values[11] == 1
    return dict(state=_snake_state(debug, qemu=qemu), keys=values[8], events=values[9],
                buttons=values[15], position=values[16:18])


def _send_reference(debug, method, **kwargs):
    meta = debug.screenshot()['metadata']
    result = debug.call('input.mouse.' + method, dict(session_id=debug.session_id,
        frame_id=meta['frame_id'], mode_id=meta['mode_id'], **kwargs))
    assert result['accepted'] and result['delivery'] == 'queued'
    _advance(debug, qemu=False, milliseconds=120)


def _click(debug, target, qemu, packets, button='left'):
    x, y = target
    if qemu:
        prior = _sample(debug, True)
        before = debug.call('input.mouse.state')
        assert before['mouse']['min_x'] == before['mouse']['min_y'] == 0
        assert (before['mouse']['max_x'], before['mouse']['max_y']) == (319, 199)
        clicked = debug.click(x // 2, y, delivery='observed-int33', session_id=debug.session_id,
            frame_id=before['frame_id'], mode_id=before['mode_id'], button=button,
            hold_ms=120, timeout_ms=30000)
        motion = clicked['motion_progress']
        if not clicked['complete']:
            # Snake's redraw can invalidate the active raster after the
            # physical press. Never press a second time. Verify application
            # consumption, release this one lease and start a new stream.
            detail = clicked['click'] or clicked
            stream = debug.video_frame_observe()
            partial = _sample(debug, qemu)
            reason = (stream['state'], stream['native'].get('reason'), detail.get('observation_refusal'))
            assert button == 'left' and clicked['outcome'] == 'observation_refused', reason
            assert detail['stage'] == 'press' and detail['next_action'] == 'release_owned_button', reason
            assert detail['observation_refusal']['code'] == 'no_completed_source_raster', reason
            assert stream['state'] == 'invalidated' and not stream['completed_source_raster'], reason
            assert partial['buttons'] == 1 and partial['position'] == target
            assert partial['events'] == (0 if target == _RESET else prior['events'] + 1)
            assert list(debug.input_state()['leases']) == [detail['lease']]
            debug.mouse_button_up(detail['lease'])
            _advance(debug, qemu=True, milliseconds=300)
            released = _sample(debug, qemu)
            assert released['buttons'] == 0 and released['events'] == partial['events']
            assert not debug.input_state()['leases'] and not debug.input_state()['pending_edges']
            restarted = debug.video_frame_start()
            assert restarted['stream'] != stream['stream']
            assert debug.video_frame_advance()['advance_completed']
            assert stream['native']['reason'] == 'configuration-changed'
            assert detail['observation_refusal']['raster_state'] == 'invalidated'
            assert detail['observation_refusal']['raster_reason'] == stream['native']['reason']
        else:
            assert button == 'right' and clicked['next_action'] is None
        assert motion['planned'] == len(motion['verified']) == motion['attempted']
        assert clicked['target_landing']['position'] == [x, y]
        packets.append(motion['planned'])
        _advance(debug, qemu=True, milliseconds=120)
        assert not debug.input_state()['pending_edges'] and not debug.input_state()['leases']
        after = debug.call('input.mouse.state')['observation']
        for edge in ('press', 'release'):
            previous = before['observation']['button_edges'][edge][button]
            assert after['button_edges'][edge][button] == dict(
                count=previous['count'] + 1, last_position=[x, y])
    else:
        _send_reference(debug, 'move', x=x, y=y)
        landed = _sample(debug, False)
        assert landed['position'] == target, landed
        _send_reference(debug, 'button', button=button, pressed=True)
        _send_reference(debug, 'button', button=button, pressed=False)
    driver = debug.call('input.mouse.state')['mouse']
    actual = _sample(debug, qemu)
    assert tuple(actual['position']) == (driver['x'], driver['y']) == target
    assert actual['buttons'] == driver['buttons'] == actual['keys'] == 0
    return actual


def _play(tmp_path, qemu, exe, options, record_property):
    assert digest(SNAKE) == SNAKE_SHA
    folder = tmp_path / ('native' if qemu else 'reference')
    folder.mkdir()
    source = folder / SNAKE.name
    source.write_bytes(SNAKE.read_bytes())
    packets = []
    states = []
    with Project.create(tmp_path / (folder.name + '.fdb'), source) as project:
        project.analyze(max_instructions=6000)
        with project.debugger(str(exe), folder, **options) as debug:
            owner = debug.vm.process if qemu else debug.rpc.process
            _advance(debug, qemu=qemu, milliseconds=400)
            if qemu:
                _settle_boot_events(debug)
                debug.video_frame_start()
                assert debug.video_frame_advance()['advance_completed']
            initial = _sample(debug, qemu)
            assert initial['state']['paused'] == 1 and initial['state']['tick_count'] == 0
            assert initial['events'] == initial['keys'] == 0
            control = _click(debug, _STEP, qemu, packets, button='right')
            assert control['state'] == initial['state'] and control['events'] == 0
            states.append(control)
            for tick in range(1, 5):
                result = _click(debug, _STEP, qemu, packets)
                assert result['events'] == result['state']['tick_count'] == tick
                assert result['state']['paused'] == 1
                assert result['state']['cells'] == list(range(308 + tick, 308 + tick - (4 if tick == 4 else 3), -1))
                states.append(result)
            grown = result['state']
            vram = _physical(debug, 0xa0000, 64000, qemu=qemu)
            assert vram[104 * 320 + 104] == 10 and vram[120 * 320 + 240] == 12
            assert grown['score'] == 1 and grown['food_cell'] == 389 and grown['rng_seed'] == 10589
            queued = _click(debug, _UP, qemu, packets)
            assert queued['events'] == 5
            assert queued['state'] == dict(grown, pending_direction=0, turn_queued=1)
            states.append(queued)
            result = _click(debug, _STEP, qemu, packets)
            assert result['events'] == 6
            assert result['state'] == dict(grown, cells=[282, 312, 311, 310], direction=0,
                                           pending_direction=0, tick_count=5)
            states.append(result)
            vram = _physical(debug, 0xa0000, 64000, qemu=qemu)
            assert vram[96 * 320 + 104] == 10 and vram[104 * 320 + 104] == 2
            reset = _click(debug, _RESET, qemu, packets)
            assert reset['events'] == 0 and reset['state'] == initial['state']
            states.append(reset)
            if qemu:
                record_property('motion_packets', ','.join(map(str, packets)))
                assert max(packets) >= 50
                record_property('released_after_redraw', len(packets) - 1)
                record_property('observed_motion_packets', sum(packets))
            point = debug.breakpoint(_base(debug, qemu=qemu) + 0xcd)
            _press(debug, 'escape', qemu=qemu, terminal=True)
            assert _physical(debug, 0x449, 1, qemu=qemu) == b'\x03'
            assert _exit(debug, point, qemu=qemu)['exit_code'] == 0
        assert owner.poll() == 0
    assert digest(source) == digest(SNAKE) == SNAKE_SHA
    return states


def test_paired_snake_mouse_step_growth_turn_and_reset(
        tmp_path, clock_runtime, clock_disk, mouse_inputs, record_property):
    reference = os.environ.get('FDISBULL_DOSBOX')
    if not reference:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_MOUSE') == '1':
            pytest.fail('The paired Snake case requires FDISBULL_DOSBOX')
        pytest.skip('Set FDISBULL_DOSBOX for the paired Snake case')
    disk = prepare_mouse_disk(clock_disk['image'], tmp_path / 'mouse.img',
                              mouse_inputs['driver'], clock_runtime['mcopy'])
    options = launch_options(clock_runtime, disk, qemu_clock='virtual', qemu_retrace='precise',
                             qemu_checkpoint_tool=mouse_inputs['checkpoint'], boot_timeout_ms=60000)
    for key, path in [('source', SNAKE), ('dosbox', reference), ('qemu', clock_runtime['executable']),
                      ('driver', mouse_inputs['driver']), ('boot', clock_disk['image'])]:
        record_property(key + '_sha256', digest(path))
    first = _play(tmp_path, False, reference, {'backend': 'dosbox'}, record_property)
    second = _play(tmp_path, True, clock_runtime['executable'], options, record_property)
    assert first == second
    assert digest(disk['image']) == disk['prepared_sha256']
    assert digest(mouse_inputs['driver']) == CTMOUSE_SHA256
    assert digest(clock_disk['image']) == clock_disk['prepared_sha256']
    record_property('matched_mouse_samples', len(first))
    record_property('matched_states_sha256', sha256(json.dumps(first, sort_keys=True).encode()).hexdigest())
    record_property('game_exit_code', 0)


# Cell centres, left to right: 306..309. The cursor stays well away from
# these samples. SNAKE.ASM draw_cell uses a 30-column board at (8,24).
_CELLS = [[x, 107] for x in (59, 67, 75, 83)]
_STEP_POINT = [_STEP[0] // 2, _STEP[1]]


def _position_step(debug):
    """Caller-owned motion only. No button, text command or scene prep here."""
    cursor = debug.observe_int33_mouse()
    edges = cursor['button_edges']
    last_motion = None
    for count in range(101):
        if cursor['position'] == list(_STEP):
            assert count and cursor['buttons'] == 0 and cursor['driver']['sha256'] == CTMOUSE_SHA256
            assert _sample(debug, True)['position'] == _STEP
            return cursor, count, last_motion
        assert count < 100, 'Snake cursor did not land within the packet bound'
        raster = cursor['raster']
        packet = debug.mouse_move_int33(*_STEP_POINT, stream=raster['stream'],
                                        frame_id=raster['frame_id'], step_toward=True)
        last_motion = packet['input']['sequences'][-1]
        _advance(debug, qemu=True, milliseconds=50)
        cursor = debug.observe_int33_mouse()
        assert cursor['position'] == packet['expected_position']
        assert cursor['raster']['stream'] == raster['stream']
        assert cursor['raster']['frame_id'] > raster['frame_id']
        assert cursor['button_edges'] == edges and cursor['buttons'] == 0


def _step_revisions(project, root, capture, raster, samples, *, motion):
    from fdisbull.progressive_scenes import resource_inventory
    from fdisbull.scene_bundles import identity

    # Sample the observed VGA palette, then require the old tail to clear,
    # the old head to become body and the next cell to become the head.
    tail, body, head, empty = [item['rgb'] for item in samples]
    assert tail == body and len({tuple(rgb) for rgb in (body, head, empty)}) == 3
    expected = [dict(x=x, y=y, rgb=rgb) for (x, y), rgb in
                zip(_CELLS, (empty, body, body, head), strict=True)]
    context = dict(state='Snake paused before the first step', triggers=['physical left click'])
    board = dict(pixels=dict(samples=samples))
    doc = dict(format='fdisbull-scene-1', width=320, height=200, mode_id=raster['mode_id'],
        reference=capture['artifact'], context=context, match=board,
        objects=[dict(name='Step', aliases=[], context=context,
            area=dict(rect=[143, 151, 146, 154]), point=_STEP_POINT, visible=board,
            ready=board, enabled=board, action=dict(kind='click', button='left', hold_ms=120),
            outcome=dict(pixels=dict(samples=expected)), guest_ms=1800 if motion else 1000,
            timeout_ms=60000 if motion else 15000)])
    scene = project.debug_save_scene('paused-snake', doc)
    target = scene['definition']['objects'][0]['id']
    action = dict(name='single-step', kind='scene', scene_revision=scene['id'], object_id=target,
        dependencies=[dict(name='step-control', status='resolved', evidence=['SNAKE.ASM poll_mouse'])],
        evidence=['Paused STEP accepts CX=288 DX=152 on the rising left edge'])
    workflow = project.debug_save_workflow('snake-step', dict(format='fdisbull-progressive-workflow-1',
        source=identity(project, 1), inventory=resource_inventory(root, engine='DOS', profile='snake',
        adapter='qemu-dos'), research=[], actions=[action]), resource_root=root)
    public = dict(id='private-step', label='Step', aliases=[], description='Advance one tick.',
        inventory=False, scene_object=target, bindings=[dict(verb='press', item=None,
        action=action['name'], dispatch=dict(kind='scene'))])
    projection = project.debug_save_text_projection('snake-text', dict(format='fdisbull-text-projection-1',
        workflow_revision=workflow['id'], contexts=[dict(id='private-board', title='Snake',
        description='Paused.', scene_revision=scene['id'], partial=True, objects=[public])]))
    return scene['id'], target, workflow['id'], projection['id'], expected


def _step_once(debug, root, record_property, motion):
    from test_qemu_scene_interaction_native import _public_text

    _settle_boot_events(debug)
    debug.video_frame_start()
    assert debug.video_frame_advance()['advance_completed']
    if motion:
        cursor = debug.observe_int33_mouse()
        assert cursor['position'] != list(_STEP) and not cursor['buttons']
    else:
        cursor, packets, last_motion = _position_step(debug)
    before = _sample(debug, True)
    assert before['events'] == before['keys'] == before['buttons'] == before['state']['tick_count'] == 0
    assert before['state']['paused'] == 1 and before['state']['cells'] == [308, 307, 306]
    raster = cursor['raster']
    selection = dict(stream=raster['stream'], frame_id=raster['frame_id'])
    samples = debug.video_frame_probe(_CELLS, **selection)['samples']
    capture = debug.capture_video_frame('before-step.png', **selection)
    scene, target, workflow, projection, expected = _step_revisions(
        debug.project, root, capture, raster, samples, motion=motion)
    observed = debug.workflow_observe(workflow, action='single-step', resource_root=root, position_cursor=motion)
    assert observed['input_profile'] == ('scene-1-motion-click' if motion else 'scene-1-positioned-click')
    view = _public_text(debug, projection, root, position_cursor=motion)
    button, = view['objects']
    assert view['complete'] and view['policy']['fair_play']
    assert button['label'] == 'Step' and button['verbs'] == ['press']
    assert debug.clock_observe()['virtual_ns'] == cursor['clock']['virtual_ns']
    assert _sample(debug, True) == before

    # One submission. Losing the raster after the press is not permission to retry.
    request = dict(verb='press', target=button['id'], context_token=view['context']['token'])
    response = _public_text(debug, projection, root, request, position_cursor=motion)
    assert response == dict(status='incomplete', complete=False, message='Action unavailable or incomplete.')
    started, failed = debug.project.debug_workflow_receipts(workflow)
    assert started['status'] == 'started' and started['attempt'] == failed['attempt']
    assert failed['status'] == 'failed' and 'result' not in failed
    assert failed['scene_revision'] == scene and failed['object_id'] == target
    action = failed['scene_action']
    assert action['status'] == 'input-unconfirmed' and not action['complete'] and not action['polls'], action['status']
    assert action['delivery'] == 'observed-int33'
    click = action['input']
    assert click['source_target'] == _STEP_POINT and click['target'] == list(_STEP)
    if motion:
        position = action['positioning']
        steps = position['steps']
        packets = len(steps)
        assert position['planned'] == packets == 26
        assert position['origin'] == cursor['position'] and position['landing']['position'] == list(_STEP)
        assert all(row['outcome'] == 'confirmed' and row['scene_status'] == 'matched'
                   and row['initial_outcome'] is False for row in steps)
        assert all(not row['motion']['observed']['buttons'] for row in steps)
        sequences = [v for row in steps for v in row['motion']['queued']['sequences']]
        assert sequences == list(range(sequences[0], sequences[-1]+1))
        last_motion = sequences[-1]
        assert click['before']['raster']['frame_id'] == position['landing']['frame_id'] > raster['frame_id']
    else:
        assert 'positioning' not in action
        assert click['before']['raster']['frame_id'] == raster['frame_id']
    assert click['before']['raster']['stream'] == raster['stream']
    assert click['outcome'] == 'observation_refused' and click['stage'] == 'press'
    assert click['hold'] is None and click['release'] is None
    assert click['observation_refusal']['code'] == 'no_completed_source_raster'
    invalid = debug.video_frame_observe()
    assert invalid['state'] == 'invalidated' and invalid['native']['reason'] == 'configuration-changed'
    assert click['next_action'] == action['next_action'] == 'release_owned_button'
    held = _sample(debug, True)
    assert held['buttons'] == held['events'] == held['state']['tick_count'] == 1
    assert held['position'] == _STEP and held['keys'] == 0
    state = debug.input_state()
    assert state['valid'] and not state['pending_edges']
    lease = click['lease']
    # The only queue entries after placement must be this make and the
    # caller's explicit break, with no implicit motion or second attempt.
    make = click['press']['queued']
    assert make['lease'] == lease and make['sequence'] == last_motion + 1
    assert state['leases'] == {lease: click['lease_state']}
    owned = state['leases'][lease]
    assert owned['device'] == 'mouse' and owned['button'] == 'left' and owned['release'] is None
    released = debug.mouse_button_up(lease)
    assert released['lease'] == lease and released['sequence'] == make['sequence'] + 1
    _advance(debug, qemu=True, milliseconds=300)
    assert _sample(debug, True) == dict(held, buttons=0)
    state = debug.input_state()
    assert state['valid'] and not state['pending_edges'] and not state['leases']

    fresh = debug.video_frame_start()
    assert fresh['stream'] != raster['stream']
    assert debug.video_frame_advance()['advance_completed']
    after = debug.observe_int33_mouse()
    assert after['buttons'] == 0 and after['position'] == list(_STEP)
    assert after['raster']['stream'] == fresh['stream']
    for edge in ('press', 'release'):
        prior = cursor['button_edges'][edge]['left']
        assert after['button_edges'][edge]['left'] == dict(count=prior['count'] + 1, last_position=list(_STEP))
    selected = dict(stream=fresh['stream'], frame_id=after['raster']['frame_id'])
    assert debug.video_frame_probe(_CELLS, **selected)['samples'] == expected
    captured = debug.capture_video_frame('after-step.png', **selected)
    assert debug.project.debug_workflow_receipts(workflow) == [started, failed]
    assert debug._fair_play and debug._spatial_mode == 'physical'
    record_property('workflow_motion_packets' if motion else 'caller_motion_packets', packets)
    record_property('before_raster_sha256', capture['metadata']['pixel_sha256'])
    record_property('after_raster_sha256', captured['metadata']['pixel_sha256'])
    record_property('text_action', 'incomplete; explicit release; independent new-stream observation')
    return _sample(debug, True)


@pytest.mark.parametrize('motion', [False, True], ids=['positioned', 'motion'])
def test_paired_snake_positioned_text_step_after_redraw(
        tmp_path, clock_runtime, clock_disk, mouse_inputs, record_property, motion):
    """One physical STEP with a failed text receipt and separately verified game effect."""
    reference = os.environ.get('FDISBULL_DOSBOX')
    if not reference:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_MOUSE') == '1':
            pytest.fail('The paired Snake case requires FDISBULL_DOSBOX')
        pytest.skip('Set FDISBULL_DOSBOX for the paired Snake case')
    assert digest(SNAKE) == SNAKE_SHA
    disk = prepare_mouse_disk(clock_disk['image'], tmp_path / 'mouse.img',
                              mouse_inputs['driver'], clock_runtime['mcopy'])
    options = launch_options(clock_runtime, disk, qemu_clock='virtual', qemu_retrace='precise',
        qemu_checkpoint_tool=mouse_inputs['checkpoint'], boot_timeout_ms=60000,
        spatial_mode='physical', fair_play=True)
    states = []
    for qemu, executable in ((False, reference), (True, clock_runtime['executable'])):
        folder = tmp_path / ('native' if qemu else 'reference')
        folder.mkdir()
        source = folder / SNAKE.name
        source.write_bytes(SNAKE.read_bytes())
        with Project.create(tmp_path / (folder.name + '.fdb'), source) as project:
            project.analyze(max_instructions=6000)
            with project.debugger(str(executable), folder, **(options if qemu else {'backend': 'dosbox'})) as debug:
                owner = debug.vm.process if qemu else debug.rpc.process
                _advance(debug, qemu=qemu, milliseconds=400)
                initial = _sample(debug, qemu)
                assert initial['state']['paused'] == 1 and initial['state']['tick_count'] == 0
                assert initial['events'] == initial['keys'] == initial['buttons'] == 0
                vram = _physical(debug, 0xa0000, 64000, qemu=qemu)
                assert [vram[y*320+x] for x, y in _CELLS] == [2, 2, 10, 0]
                after = (_step_once(debug, folder, record_property, motion) if qemu else
                         _click(debug, _STEP, False, []))
                assert after['position'] == _STEP and after['events'] == 1
                assert after['keys'] == after['buttons'] == 0
                assert after['state'] == dict(initial['state'], cells=[309, 308, 307], tick_count=1)
                vram = _physical(debug, 0xa0000, 64000, qemu=qemu)
                assert [vram[y*320+x] for x, y in _CELLS] == [0, 2, 2, 10]
                states.append(after)
                point = debug.breakpoint(_base(debug, qemu=qemu) + 0xcd)
                _press(debug, 'escape', qemu=qemu, terminal=True)
                assert _physical(debug, 0x449, 1, qemu=qemu) == b'\x03'
                assert _exit(debug, point, qemu=qemu)['exit_code'] == 0
            assert owner.poll() == 0
        assert digest(source) == SNAKE_SHA
    assert states[0] == states[1]
    assert digest(disk['image']) == disk['prepared_sha256']
    assert digest(clock_disk['image']) == clock_disk['prepared_sha256']
    assert digest(mouse_inputs['driver']) == CTMOUSE_SHA256
    for key, path in [('source', SNAKE), ('dosbox', reference), ('qemu', clock_runtime['executable']),
                      ('driver', mouse_inputs['driver']), ('boot', clock_disk['image'])]:
        record_property(key + '_sha256', digest(path))
    record_property('matched_step_sha256', sha256(json.dumps(states[0], sort_keys=True).encode()).hexdigest())
