"""Opt-in private QEMU clock/disk/CuteMouse gate. Guest code is authored here."""
from contextlib import contextmanager
import struct

import pytest

from fdisbull.cli import respond
from fdisbull.debugger import DebugWorkspace
from fdisbull.progressive_scenes import resource_inventory
from fdisbull.project import Project
from fdisbull.scene_bundles import identity
from fdisbull.scenes import SceneError
from support.dos_process_fixture import assemble
from support.qemu_dos_mouse_fixture import prepare_mouse_disk
from test_qemu_clock_budget_native import clock_disk, clock_runtime
from test_qemu_dos_mouse_coordinate_native import _CLICK_ASSEMBLY, _park, _settle_boot_events
from test_qemu_dos_mouse_native import mouse_inputs
from test_qemu_dos_process_native import com_address, launch_options
from test_qemu_scene_interaction import definition


# Row 1, column 3 changes only after this guest sees make followed by break.
PROGRAM = '%define CASE 0\n' + _CLICK_ASSEMBLY.replace(
    'released:\n    inc byte [es:0]', 'released:\n    mov byte [es:323], 15\n    inc byte [es:0]')


@pytest.fixture
def positioned_door(tmp_path, clock_runtime, clock_disk, mouse_inputs):
    with authored_door(tmp_path, clock_runtime, clock_disk, mouse_inputs) as scene:
        yield scene


@contextmanager
def authored_door(tmp_path, clock_runtime, clock_disk, mouse_inputs, *, prepare_ms=None):
    """Allow another client to use the pinned scene after the authoring guest exits."""
    baseline = prepare_mouse_disk(clock_disk['image'], tmp_path / 'mouse-boot.img',
                                  mouse_inputs['driver'], clock_runtime['mcopy'])
    # The reconnect case requires a stable opening raster. Keep the live
    # polling counter in unused VGA memory there. The door pixel at offset
    # 323 still changes only after the guest receives both button edges.
    program = PROGRAM if prepare_ms is None else PROGRAM.replace('inc byte [es:0]', 'inc byte [es:64000]')
    code = assemble(tmp_path, 'scene-click', program, clock_runtime['nasm'])
    ready, pressed, _ = struct.unpack('<3H', code[-6:])
    # Inventory only the immutable authored program, outside the live project and disk.
    root = tmp_path / 'program'
    root.mkdir()
    binary = root / 'SCENE.COM'
    binary.write_bytes(code)
    options = launch_options(clock_runtime, baseline, qemu_clock='virtual', qemu_retrace='precise',
                             spatial_mode='physical', fair_play=True)
    if prepare_ms is not None:
        # Use the same checkpoint disk on the authoring and Player launches.
        options.update(qemu_checkpoint_tool=mouse_inputs['checkpoint'])
    with Project.create(tmp_path / 'scene.fdb', binary, image='com') as project:
        project.analyze(max_instructions=4096)
        with project.debugger(str(clock_runtime['executable']), root, **options) as debug:
            info = debug.dos_process_info()
            if prepare_ms is None:
                _park(debug, com_address(info, ready), qemu=True)
            else:
                from fdisbull.qemu_clock import clock_timer_stop_is_ordinary
                assert clock_timer_stop_is_ordinary(debug.clock_advance(prepare_ms * 1_000_000))
            _settle_boot_events(debug)
            debug.video_frame_start()
            assert debug.video_frame_advance()['advance_completed']
            sample = debug.observe_int33_mouse()
            raster = sample['raster']
            capture = debug.capture_video_frame('reference.png', stream=raster['stream'],
                                                frame_id=raster['frame_id'])
            doc = definition(capture['artifact'], raster['mode_id'])
            doc['objects'][0].update(guest_ms=1000, timeout_ms=15000,
                outcome={'not': {'pixels': {'samples': [dict(x=3, y=1, rgb=[0, 0, 0])]}}})
            saved = project.debug_save_scene('room', doc)
            process = debug.vm.process
            yield debug, saved, raster, com_address(info, pressed), root, sample['clock']['virtual_ns']
            state = debug.input_state()
            assert state['valid'] and not state['leases'] and not state['pending_edges']
            assert debug._fair_play and debug._spatial_mode == 'physical'
        assert process.poll() is not None
    assert binary.read_bytes() == code


@pytest.mark.parametrize('interrupt', [False, True])
def test_native_positioned_scene_click_and_navigation(positioned_door, interrupt):
    debug, saved, raster, pressed, _, initial_ns = positioned_door
    assert debug.scene_navigation(saved['id'], [4, 4])['classification'] == 'blocked'
    assert debug.scene_navigation(saved['id'], [7, 7])['classification'] == 'clear'
    assert debug.clock_observe()['virtual_ns'] == initial_ns
    click = dict(scene=saved['id'], object='door', delivery='observed-int33',
                 session_id=raster['session_id'], mode_id=raster['mode_id'],
                 frame_id=raster['frame_id'], slice_ms=20)
    if interrupt:
        point = debug.breakpoint(pressed)
        with pytest.raises(SceneError) as failure:
            debug.scene_click(**click)
        result = failure.value.result
        assert result['status'] == 'stopped' and result['polls'] == []
        assert result['stop']['session']['stop_reason']['breakpoint_ids'] == [point['breakpoint_id']]
        assert result['next_action'] == 'release_owned_button'
        assert result['input']['release'] is None
        debug.delete_breakpoint(point['breakpoint_id'])
        debug.mouse_button_up(result['input']['lease'])
        debug.clock_advance(50_000_000)
    else:
        result = debug.scene_click(**click)
        assert result['status'] == 'matched' and result['complete']
        assert result['input']['effect'] == 'press_and_release_observed'
        assert result['after']['frame']['frame_id'] > raster['frame_id']
        assert result['after']['predicate_matched'] is True


def _door_revisions(project, root, scene):
    door = scene['definition']['objects'][0]['id']
    action = dict(name='private-open', kind='scene', scene_revision=scene['id'], object_id=door,
                  dependencies=[dict(name='door-position', status='resolved', evidence=['authored COM'])],
                  evidence=['guest changes a pixel after observing press and release'])
    workflow = project.debug_save_workflow('door-route', dict(format='fdisbull-progressive-workflow-1',
        source=identity(project, 1), inventory=resource_inventory(root, engine='DOS', profile='door',
        adapter='qemu-dos'), research=[], actions=[action]), resource_root=root)
    public = dict(id='private-door', label='Door', aliases=[], description='A door.', inventory=False,
                  scene_object=door, bindings=[dict(verb='open', item=None, action=action['name'],
                                                   dispatch=dict(kind='scene'))])
    projection = project.debug_save_text_projection('door-text', dict(format='fdisbull-text-projection-1',
        workflow_revision=workflow['id'], contexts=[dict(id='private-room', title='Room',
        description='A room.', scene_revision=scene['id'], partial=True, objects=[public])]))
    return workflow['id'], projection['id']


def _public_text(debug, projection, root, request=None, *, position_cursor=False):
    params = dict(project=str(debug.project.path), run=debug.run_id, projection=projection, resource_root=str(root))
    if position_cursor:
        params['position_cursor'] = True
    method = 'debug-text-observe' if request is None else 'debug-text-act'
    if request is not None:
        params['request'] = request
    workspace = DebugWorkspace()
    workspace.sessions[debug.run_id] = debug
    try:
        reply = respond(dict(id=1, method=method, params=params), debugger=workspace)
        assert reply['ok'], reply
        return reply['result']
    finally:
        workspace.sessions.clear()


@pytest.mark.parametrize('route', ['workflow', 'text', 'text-interrupted', 'script', 'script-interrupted'])
def test_native_positioned_door_workflow_and_text(positioned_door, route):
    debug, scene, raster, pressed, root, initial_ns = positioned_door
    workflow, projection = _door_revisions(debug.project, root, scene)
    interrupted = route.endswith('-interrupted')
    if interrupted:
        point = debug.breakpoint(pressed)
    observed = debug.workflow_observe(workflow, action='private-open', resource_root=root)
    assert observed['input_profile'] == 'scene-1-positioned-click'
    assert observed['workflow_revision'] == workflow
    assert observed['observation']['status'] == 'matched'
    assert debug.clock_observe()['virtual_ns'] == initial_ns
    if route == 'workflow':
        response = debug.workflow_act(workflow, 'private-open', resource_root=root)
    elif route.startswith('script'):
        from test_qemu_scene_script import saved
        params = dict(projection=projection, resource_root=str(root))
        plan = [dict(op='text-observe', **params, **{'as': 'view'}),
                dict(op='assert', value='$view.objects.0.label', equals='Door'),
                dict(op='text-act', **params, request=dict(verb='open', target='$view.objects.0.id',
                     context_token='$view.context.token')),
                dict(op='assert', value=True, equals=True)]
        report = saved(debug.project, debug, *plan)
        assert report['ok'] is not interrupted, report['error']
        assert report['completed_steps'] == (2 if interrupted else 4)
        assert 'private-open' not in str(report['steps'])
        if interrupted:
            assert len(report['steps']) == 3 and report['input_cleanup'] is None
    else:
        view = _public_text(debug, projection, root)
        assert view['complete'] and view['policy']['fair_play'], view
        door, = view['objects']
        assert door['label'] == 'Door' and door['verbs'] == ['open']
        assert debug.clock_observe()['virtual_ns'] == initial_ns
        request = dict(verb='open', target=door['id'], context_token=view['context']['token'])
        response = _public_text(debug, projection, root, request)
        if interrupted:
            assert response == dict(status='incomplete', complete=False, message='Action unavailable or incomplete.')
        else:
            assert response == dict(status='success', complete=True, message='Action completed.')

    started, done = debug.project.debug_workflow_receipts(workflow)
    assert started['status'] == 'started' and started['attempt'] == done['attempt']
    assert done['workflow_revision'] == workflow and done['scene_revision'] == scene['id']
    assert done['object_id'] == scene['definition']['objects'][0]['id']
    if interrupted:
        assert done['status'] == 'failed' and 'result' not in done
        result = done['scene_action']
        assert result['status'] == 'stopped' and not result['complete'] and not result['polls']
        assert result['stop']['session']['stop_reason']['breakpoint_ids'] == [point['breakpoint_id']]
        assert result['next_action'] == 'release_owned_button' and result['input']['release'] is None
        lease = result['input']['lease']
        assert list(debug.input_state()['leases']) == [lease]
        debug.delete_breakpoint(point['breakpoint_id'])
        debug.mouse_button_up(lease)
        debug.clock_advance(50_000_000)
    else:
        assert done['status'] == 'returned'
        result = done['result']
        if route == 'workflow':
            assert response['receipt'] == done['id'] and response['result'] == result
        assert result['complete'] and result['status'] == 'matched'
        assert result['input']['effect'] == 'press_and_release_observed'
        assert result['after']['frame']['frame_id'] > raster['frame_id']
        assert result['after']['predicate_matched'] is True
    assert result['delivery'] == 'observed-int33' and 'positioning' not in result
