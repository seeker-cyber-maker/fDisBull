"""Opt-in QEMU clock/DOS/CuteMouse gate for a guest-observed moving cursor."""
import struct

import pytest

from fdisbull.project import Project
from fdisbull.scenes import SceneError
from support.dos_process_fixture import assemble
from support.qemu_dos_mouse_fixture import prepare_mouse_disk
from test_qemu_clock_budget_native import clock_disk, clock_runtime
from test_qemu_dos_mouse_coordinate_native import _park, _settle_boot_events
from test_qemu_dos_mouse_native import mouse_inputs
from test_qemu_dos_process_native import com_address, launch_options, read_bytes
from test_qemu_scene_interaction import definition


# AX=3 is independent of the host's passive reads of resident driver offsets.
# Retain the guest's actual last position, press/release positions and count.
PROGRAM = r'''
bits 16
org 100h
    push cs
    pop ds
    mov ax,13h
    int 10h
    mov ax,0a000h
    mov es,ax
    xor ax,ax
    int 33h
    mov ax,4
    mov cx,318
    mov dx,88
    int 33h
    mov ax,0bh
    int 33h
ready:
    nop
poll:
    inc byte [es:0]
    mov ax,3
    int 33h
    mov [last],cx
    mov [last+2],dx
    cmp cx,326
    jb check
travel:
    nop
%if DISABLE
    mov byte [es:321],15
%endif
check:
    test bx,1
    jz poll
    inc word [edges]
    mov [pressed],cx
    mov [pressed+2],dx
held:
    inc byte [es:0]
    mov ax,3
    int 33h
    test bx,1
    jnz held
    inc word [edges]
    mov [released],cx
    mov [released+2],dx
    mov byte [es:323],15
done:
    inc byte [es:0]
    jmp done
last: dw 0,0
pressed: dw 0,0
released: dw 0,0
edges: dw 0
db 'MOV1'
dw ready,travel,last
'''


@pytest.fixture
def moving_scene(tmp_path, clock_runtime, clock_disk, mouse_inputs, case):
    disk = prepare_mouse_disk(clock_disk['image'], tmp_path / 'mouse-boot.img',
                              mouse_inputs['driver'], clock_runtime['mcopy'])
    source = f"%define DISABLE {int(case == 'disabled')}\n" + PROGRAM
    # The extra symbol locates the first instruction after the guest itself
    # recorded the press. Existing cases retain the same COM bytes.
    if case == 'press-stop':
        source = source.replace("db 'MOV1'", "dw held\ndb 'MOV1'")
    code = assemble(tmp_path, 'moving-click', source, clock_runtime['nasm'])
    assert code[-10:-6] == b'MOV1'
    ready, travel, report = struct.unpack('<3H', code[-6:])
    root = tmp_path / 'program'
    root.mkdir()
    binary = root / 'MOTION.COM'
    binary.write_bytes(code)
    options = launch_options(clock_runtime, disk, qemu_clock='virtual', qemu_retrace='precise',
                             spatial_mode='physical', fair_play=True)
    with Project.create(tmp_path / 'moving.fdb', binary, image='com') as project:
        project.analyze(max_instructions=4096)
        with project.debugger(str(clock_runtime['executable']), root, **options) as debug:
            info = debug.dos_process_info()
            held = com_address(info, struct.unpack('<H', code[-12:-10])[0]) if case == 'press-stop' else None
            _park(debug, com_address(info, ready), qemu=True)
            _settle_boot_events(debug)
            debug.video_frame_start()
            assert debug.video_frame_advance()['advance_completed']
            sample = debug.observe_int33_mouse()
            assert sample['position'] == [318, 88]
            raster = sample['raster']
            capture = debug.capture_video_frame('reference.png', stream=raster['stream'],
                                                frame_id=raster['frame_id'])
            doc = definition(capture['artifact'], raster['mode_id'])
            doc['objects'][0].update(guest_ms=1500, timeout_ms=30000, point=[170, 96],
                area=dict(rect=[169, 95, 172, 98]),
                outcome={'not': {'pixels': {'samples': [dict(x=3, y=1, rgb=[0, 0, 0])]}}})
            saved = project.debug_save_scene('room', doc)
            yield debug, root, saved, sample, com_address(info, travel), com_address(info, report), held
            assert not debug.input_state()['leases'] and not debug.input_state()['pending_edges']
            assert debug._fair_play and debug._spatial_mode == 'physical'
            process = debug.vm.process
        assert process.poll() is not None
    assert binary.read_bytes() == code


@pytest.mark.parametrize('case', ['complete', 'breakpoint', 'disabled'])
def test_native_scene_position_uses_guest_motion_before_any_press(moving_scene, case):
    debug, _, saved, sample, travel, report, _ = moving_scene
    raster = sample['raster']
    click = dict(scene=saved['id'], object='door', delivery='observed-int33',
                 session_id=raster['session_id'], mode_id=raster['mode_id'],
                 frame_id=raster['frame_id'], slice_ms=20, position_cursor=True)
    if case == 'breakpoint':
        point = debug.breakpoint(travel)
    if case == 'complete':
        result = debug.scene_click(**click)
        assert result['complete'] and result['status'] == 'matched'
        assert result['input']['effect'] == 'press_and_release_observed'
        assert result['after']['frame']['frame_id'] > result['positioning']['landing']['frame_id']
        assert result['positioning']['landing']['position'] == [340, 96]
        assert len(result['positioning']['steps']) == 6
        expected = (340, 96, 340, 96, 340, 96, 2)
    else:
        with pytest.raises(SceneError) as failure:
            debug.scene_click(**click)
        result = failure.value.result
        assert result['input'] is None and not result['complete']
        assert len(result['positioning']['steps']) == 2
        if case == 'breakpoint':
            assert result['status'] == 'stopped'
            assert result['stop']['session']['stop_reason']['breakpoint_ids'] == [point['breakpoint_id']]
            debug.delete_breakpoint(point['breakpoint_id'])
        else:
            assert result['status'] == 'scene-changed'
        expected = (326, 92, 0, 0, 0, 0, 0)
    observed = struct.unpack('<7H', read_bytes(debug, report, 14))
    assert observed == expected


def _stationary(debug, report):
    """Identity of the stopped picture, guest report and physical controller."""
    cursor = debug.observe_int33_mouse()
    return (cursor['clock']['epoch'], cursor['clock']['virtual_ns'], cursor['raster']['stream'],
            cursor['raster']['mode_id'], cursor['raster']['frame_id'], cursor['position'],
            cursor['button_edges'], read_bytes(debug, report, 14), debug.input_state())


def _motion_command(view):
    door, = view['objects']
    assert view['complete'] and view['policy']['fair_play']
    assert door['label'] == 'Door' and door['verbs'] == ['open']
    return dict(verb='open', target=door['id'], context_token=view['context']['token'])


@pytest.mark.parametrize('case', ['workflow', 'text', 'script', 'breakpoint', 'disabled', 'press-stop'])
def test_native_workflow_motion_click(moving_scene, case):
    from test_qemu_scene_interaction_native import _door_revisions
    from test_qemu_scene_script import saved

    debug, root, scene, sample, travel, report, held = moving_scene
    workflow, projection = _door_revisions(debug.project, root, scene)
    if case in ('breakpoint', 'press-stop'):
        point = debug.breakpoint(travel if case == 'breakpoint' else held)
    initial = _stationary(debug, report)
    observed = debug.workflow_observe(workflow, action='private-open', resource_root=root, position_cursor=True)
    assert observed['input_profile'] == 'scene-1-motion-click'
    checked = observed['observation']
    assert checked['status'] == 'matched' and checked['scene_revision'] == scene['id']
    assert checked['frame']['frame_id'] == sample['raster']['frame_id']
    assert checked['frame']['frame_identity']['stream'] == sample['raster']['stream']
    params = dict(projection=projection, resource_root=str(root), position_cursor=True)
    request = _motion_command(debug.text_observe(**params))
    assert _stationary(debug, report) == initial
    assert not debug.project.debug_workflow_receipts(workflow)

    interrupted = case in ('breakpoint', 'disabled', 'press-stop')
    if case == 'workflow':
        response = debug.workflow_act(workflow, 'private-open', resource_root=root, position_cursor=True)
    elif case == 'script':
        script = saved(debug.project, debug,
            dict(op='text-observe', **params, **{'as': 'view'}),
            dict(op='assert', value='$view.objects.0.label', equals='Door'),
            dict(op='text-act', **params, request=dict(verb='open', target='$view.objects.0.id',
                                                       context_token='$view.context.token')),
            dict(op='assert', value=True, equals=True))
        assert script['ok'] and script['completed_steps'] == 4, script.get('error')
        assert 'private-open' not in str(script['steps'])
        assert script['steps'][2]['result']['status'] == 'success'
    else:
        response = debug.text_act(request=request, **params)
        if interrupted:
            assert response == dict(status='incomplete', complete=False, message='Action unavailable or incomplete.')
        else:
            assert response == dict(status='success', complete=True, message='Action completed.')

    started, done = debug.project.debug_workflow_receipts(workflow)
    assert started['status'] == 'started' and done['attempt'] == started['attempt']
    assert done['workflow_revision'] == workflow and done['scene_revision'] == scene['id']
    assert done['object_id'] == scene['definition']['objects'][0]['id']
    assert done['observation']['frame']['frame_identity'] == checked['frame']['frame_identity']
    if interrupted:
        assert done['status'] == 'failed' and 'result' not in done
        result = done['scene_action']
        assert not result['complete'] and not result['polls']
    else:
        assert done['status'] == 'returned'
        result = done['result']
        if case == 'workflow':
            assert response['receipt'] == done['id'] and response['result'] == result
        assert result['complete'] and result['status'] == 'matched'

    recorded = debug.project.debug_scene_observation(result['before_observation'])['result']
    assert recorded['frame']['frame_identity'] == checked['frame']['frame_identity']
    assert result['source_identity']['virtual_ns'] == sample['clock']['virtual_ns']
    motion = result['positioning']
    assert motion['origin'] == [318, 88] and motion['target'] == [340, 96] and motion['planned'] == 6
    steps = motion['steps']
    assert [step['counts'] for step in steps] == ([[4, 4]] * 4 + [[4, 0], [2, 0]])[:len(steps)]
    if case in ('breakpoint', 'press-stop'):
        assert result['status'] == 'stopped'
        assert result['stop']['session']['stop_reason']['breakpoint_ids'] == [point['breakpoint_id']]
        debug.delete_breakpoint(point['breakpoint_id'])
    if case in ('breakpoint', 'disabled'):
        assert len(steps) == 2 and motion['landing'] is None and result['input'] is None
        if case == 'disabled':
            assert result['status'] == 'scene-changed'
        assert struct.unpack('<7H', read_bytes(debug, report, 14)) == (326, 92, 0, 0, 0, 0, 0)
        assert debug.observe_int33_mouse()['button_edges'] == sample['button_edges']
        return

    assert len(steps) == 6 and motion['landing']['position'] == [340, 96]
    frames = [checked['frame']['frame_id']] + [step['motion']['observed']['raster']['frame_id'] for step in steps]
    assert all(a < b for a, b in zip(frames, frames[1:]))
    assert all(step['motion']['observed']['button_edges'] == sample['button_edges'] for step in steps)
    click = result['input']
    assert click['before']['position'] == [340, 96] and click['source_target'] == [170, 96]
    assert click['before']['raster']['frame_id'] == frames[-1] == motion['landing']['frame_id']
    assert click['before']['raster']['stream'] == sample['raster']['stream']
    if case == 'press-stop':
        assert result['next_action'] == 'release_owned_button' and click['release'] is None
        assert struct.unpack('<7H', read_bytes(debug, report, 14)) == (340, 96, 340, 96, 0, 0, 1)
        state = debug.input_state()
        assert state['valid'] and not state['pending_edges'] and list(state['leases']) == [click['lease']]
        debug.mouse_button_up(click['lease'])
        assert debug.clock_advance(50_000_000)['clock_budget']['deadline_reached']
    else:
        assert click['effect'] == 'press_and_release_observed'
        assert result['after']['frame']['frame_id'] > frames[-1] and result['after']['predicate_matched']
    assert struct.unpack('<7H', read_bytes(debug, report, 14)) == (340, 96, 340, 96, 340, 96, 2)
    final = debug.observe_int33_mouse()
    for edge in ('press', 'release'):
        prior = sample['button_edges'][edge]['left']
        assert final['button_edges'][edge]['left'] == dict(count=prior['count'] + 1, last_position=[340, 96])
    assert debug.project.debug_workflow_receipts(workflow) == [started, done]


@pytest.mark.parametrize('case', ['without-opt-in', 'without-observe-opt-in', 'stale-raster'])
def test_native_text_motion_requires_matching_opt_in_and_stopped_raster(moving_scene, case):
    from test_qemu_scene_interaction_native import _door_revisions

    debug, root, scene, sample, _, report, _ = moving_scene
    workflow, projection = _door_revisions(debug.project, root, scene)
    params = dict(projection=projection, resource_root=str(root))
    passive = debug.text_observe(**params)
    assert passive['objects'][0]['verbs'] == []
    if case == 'without-observe-opt-in':
        command = dict(verb='open', target=passive['objects'][0]['id'],
                       context_token=passive['context']['token'])
        params['position_cursor'] = True
    else:
        command = _motion_command(debug.text_observe(**params, position_cursor=True))
    if case == 'stale-raster':
        assert debug.video_frame_advance()['advance_completed']
        assert debug.observe_int33_mouse()['raster']['frame_id'] > sample['raster']['frame_id']
        params['position_cursor'] = True
    before = _stationary(debug, report)
    reply = debug.text_act(request=command, **params)
    assert reply['status'] in ('rejected', 'incomplete') and 'private-open' not in str(reply)
    assert _stationary(debug, report) == before
    assert not debug.project.debug_workflow_receipts(workflow)
