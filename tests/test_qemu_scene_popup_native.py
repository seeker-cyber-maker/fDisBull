"""One pixel-declared popup and one independent target in an authored DOS app."""
import json
import os
import shutil
import struct

import pytest

from fdisbull.project import Project
from fdisbull.scenes import SceneError
from support.dos_process_fixture import assemble, digest
from support.qemu_dos_mouse_fixture import prepare_mouse_disk
from test_qemu_clock_budget_native import clock_disk, clock_runtime
from test_qemu_dos_mouse_coordinate_native import _park, _settle_boot_events
from test_qemu_dos_mouse_native import mouse_inputs
from test_qemu_dos_process_native import com_address, launch_options, read_bytes
from test_qemu_scene_interaction import definition
from test_qemu_scene_popup import popup_scene
from test_qemu_scene_script import saved


# Poll the real mouse interface independently of the host's driver evidence.
# Set each success pixel only after a matching down/up pair. Keep polling to
# detect any extra edge before the host's last observation.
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
    xor si,si
%ifdef TWO_CONTROLS
    mov byte [es:90 * 320 + 163],15
    mov byte [es:87 * 320 + 157],15
%if RETRY
    mov byte [es:324],15
%endif
%if !CONTINUE
    mov byte [es:322],15
%endif
%endif
ready:
    nop
poll:
    inc byte [es:0]
    mov ax,3
    int 33h
    and bx,1
    cmp bx,[button]
    je poll
    mov [button],bx
    inc word [edges]
    cmp si,16
    jae poll
    mov [points+si],cx
    mov [points+si+2],dx
    add si,4
    cmp si,8
    jb poll
    ja second
%ifndef POPUP_POSITION
    %define POPUP_POSITION ((90 << 16) | 326)
%endif
    cmp dword [points],POPUP_POSITION
    jne poll
    cmp dword [points+4],POPUP_POSITION
    jne poll
    mov byte [es:322],15
%ifdef TWO_CONTROLS
    mov byte [es:324],0
    mov byte [es:90 * 320 + 163],0
    mov byte [es:87 * 320 + 157],0
%endif
dismissed:
    nop
    jmp poll
second:
    cmp si,16
    jne poll
    cmp byte [es:322],15
    jne poll
    cmp dword [points+8],(96 << 16) | 340
    jne poll
    cmp dword [points+12],(96 << 16) | 340
    jne poll
    mov byte [es:323],15
confirmed:
    nop
    jmp poll
button: dw 0
edges: dw 0
points: times 8 dw 0
db 'POP1'
dw ready,dismissed,confirmed,edges
'''

EXPECTED = (4, 326, 90, 326, 90, 340, 96, 340, 96)

def _definition(reference, mode):
    doc = popup_scene(definition(reference, mode), (163, 90))
    doc['objects'][0].update(guest_ms=1600, timeout_ms=30000, point=[170, 96],
        area=dict(rect=[169, 95, 172, 98]),
        outcome={'not': {'pixels': {'samples': [dict(x=3, y=1, rgb=[0, 0, 0])]}}})
    return doc


def _program(tmp_path, nasm, *, controls=None):
    flags = ''
    if controls is not None:
        flags = (f'%define TWO_CONTROLS 1\n%define RETRY {int(controls != "continue")}\n'
                 f'%define CONTINUE {int(controls != "retry")}\n')
        if controls == 'retry':
            flags += '%define POPUP_POSITION ((87 << 16) | 314)\n'
    code = assemble(tmp_path, 'popup-click', flags + PROGRAM, nasm)
    assert code[-12:-8] == b'POP1'
    binary = tmp_path / 'POPUP.COM'
    binary.write_bytes(code)
    return binary, struct.unpack('<4H', code[-8:])


@pytest.mark.parametrize('route', ['direct', 'script', 'interrupt', 'recover'])
def test_native_popup_then_target(tmp_path, clock_runtime, clock_disk, mouse_inputs, route, record_property):
    disk = prepare_mouse_disk(clock_disk['image'], tmp_path / 'mouse-boot.img',
                              mouse_inputs['driver'], clock_runtime['mcopy'])
    binary, (ready, dismissed, _, report) = _program(tmp_path, clock_runtime['nasm'])
    source = digest(binary)
    options = launch_options(clock_runtime, disk, qemu_clock='virtual', qemu_retrace='precise',
                             spatial_mode='physical', fair_play=True)
    with Project.create(tmp_path / 'popup.fdb', binary, image='com') as project:
        project.analyze(max_instructions=4096)
        with project.debugger(str(clock_runtime['executable']), tmp_path, **options) as debug:
            info = debug.dos_process_info()
            _park(debug, com_address(info, ready), qemu=True)
            _settle_boot_events(debug)
            debug.video_frame_start()
            assert debug.video_frame_advance()['advance_completed']
            sample = debug.observe_int33_mouse()
            assert sample['position'] == [318, 88]
            raster = sample['raster']
            capture = debug.capture_video_frame('reference.png', stream=raster['stream'],
                                                frame_id=raster['frame_id'])
            doc = _definition(capture['artifact'], raster['mode_id'])
            scene = project.debug_save_scene('room', doc)
            args = dict(scene=scene['id'], object='door', delivery='observed-int33',
                        session_id=raster['session_id'], mode_id=raster['mode_id'],
                        frame_id=raster['frame_id'], slice_ms=20, position_cursor=True)
            with pytest.raises(SceneError) as blocked:
                debug.scene_click(**args)
            assert blocked.value.result['status'] == 'blocked'
            assert debug.clock_observe()['virtual_ns'] == sample['clock']['virtual_ns']
            args['handle_popups'] = True
            if route in ('interrupt', 'recover'):
                point = debug.breakpoint(com_address(info, dismissed))
                with pytest.raises(SceneError) as early:
                    debug.scene_click(**args)
                result = early.value.result
                assert result['status'] == 'stopped' and result['input'] is None
                assert result['stop']['session']['stop_reason']['breakpoint_ids'] == [point['breakpoint_id']]
                debug.delete_breakpoint(point['breakpoint_id'])
            elif route == 'script':
                script = saved(project, debug, dict(args, op='scene-click'),
                               dict(op='assert', value=True, equals=True))
                assert script['ok'], script.get('error')
                result = script['steps'][0]['result']
            else:
                result = debug.scene_click(**args)
            first = project.debug_scene_observation(result['popup']['observation'])['result']
            observed = struct.unpack('<9H', read_bytes(debug, com_address(info, report), 18))
            if route in ('interrupt', 'recover'):
                assert observed == (2, 326, 90, 326, 90, 0, 0, 0, 0)
            else:
                assert observed == EXPECTED
                assert result['complete'] and result['popup']['complete']
                assert first['input']['effect'] == result['input']['effect'] == 'press_and_release_observed'
                assert first['positioning']['landing']['position'] == [326, 90]
                assert result['positioning']['landing']['position'] == [340, 96]
                assert first['after']['predicate_matched'] and result['after']['predicate_matched']
                assert 0 < first['guest_elapsed_ns'] < result['guest_elapsed_ns'] <= 1_600_000_000
            assert not debug.input_state()['leases'] and not debug.input_state()['pending_edges']
            if route == 'recover':
                # The guest consumed the dismissal before the breakpoint.
                # Deliberately resume to a fresh display, then request only the
                # target. Never repeat the interrupted two-click operation.
                interrupted = result['observation']
                for _ in range(2):
                    assert debug.video_frame_advance()['advance_completed']
                current = debug.frame_probe([])
                assert current['frame_id'] > args['frame_id']
                with pytest.raises(ValueError, match='exact current retained raster'):
                    debug.scene_click(**dict(args, handle_popups=False))
                assert struct.unpack('<9H', read_bytes(debug, com_address(info, report), 18)) == observed
                result = debug.scene_click(**dict(args, handle_popups=False, frame_id=current['frame_id']))
                assert result['complete'] and 'popup' not in result
                assert result['input']['effect'] == 'press_and_release_observed'
                assert project.debug_scene_observation(interrupted)['result']['status'] == 'stopped'
                observed = struct.unpack('<9H', read_bytes(debug, com_address(info, report), 18))
                assert observed == EXPECTED
                assert not debug.input_state()['leases'] and not debug.input_state()['pending_edges']
            assert debug._fair_play and debug._spatial_mode == 'physical'
            owner = debug.vm.process
        assert owner.poll() is not None
    assert digest(binary) == source
    record_property('application_sha256', source)
    record_property('driver_sha256', digest(mouse_inputs['driver']))
    record_property('guest_edges', json.dumps(observed))
    record_property('status', result['status'])
    record_property('guest_elapsed_ns', result['guest_elapsed_ns'])


def test_dosbox_popup_reference(tmp_path, record_property):
    nasm = os.environ.get('NASM') or shutil.which('nasm')
    dosbox = os.environ.get('FDISBULL_DOSBOX')
    if not dosbox or not nasm:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_MOUSE') == '1':
            pytest.fail('Select FDISBULL_DOSBOX and NASM for the matching scene reference')
        pytest.skip('Select the DOSBox-X reference and NASM')
    binary, (ready, _, _, report) = _program(tmp_path, nasm)
    source = digest(binary)
    with Project.create(tmp_path / 'popup.fdb', binary, image='com') as project:
        project.analyze(max_instructions=4096)
        with project.debugger(dosbox, tmp_path, backend='dosbox') as debug:
            _park(debug, debug.static_base + ready - 0x100, qemu=False)
            debug.run(guest_ms=70, timeout_ms=5000, fast_forward=True)
            capture = debug.screenshot('reference.png')
            doc = _definition(capture['artifact'], capture['metadata']['mode_id'])
            scene = project.debug_save_scene('room', doc)
            result = debug.scene_click(scene['id'], 'door', handle_popups=True, slice_ms=20)
            assert result['complete'] and result['status'] == 'matched'
            assert len(result['handlers']) == 2 and result['handlers'][1]['complete']
            raw = debug.memory(debug.static_base + report - 0x100, length=18)
            observed = struct.unpack('<9H', bytes.fromhex(raw['hex']))
            assert observed == EXPECTED
    assert digest(binary) == source
    record_property('application_sha256', source)
    record_property('dosbox_sha256', digest(dosbox))
    record_property('guest_edges', json.dumps(observed))
    record_property('status', result['status'])


def _two_controls(reference, mode):
    doc = _definition(reference, mode)
    black = dict(pixels=dict(samples=[dict(x=4, y=1, rgb=[0, 0, 0])]))
    doc['handlers'].insert(0, dict(name='retry', point=[157, 87], when={'not': black},
                                  action=dict(kind='click', hold_ms=12), outcome=black))
    return doc


@pytest.mark.parametrize('active', ['continue', 'retry', 'both'])
def test_paired_dialog_uses_only_one_visible_handler(
        tmp_path, clock_runtime, clock_disk, mouse_inputs, active, record_property):
    """Observe the chosen control inside the same polling DOS application."""
    dosbox = os.environ.get('FDISBULL_DOSBOX')
    if not dosbox:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_MOUSE') == '1':
            pytest.fail('Select DOSBox-X for the paired dialog comparison')
        pytest.skip('Select DOSBox-X for the paired dialog comparison')
    disk = prepare_mouse_disk(clock_disk['image'], tmp_path / 'mouse-boot.img',
                              mouse_inputs['driver'], clock_runtime['mcopy'])
    game = tmp_path / 'game'
    game.mkdir()
    binary, (ready, _, _, report) = _program(game, clock_runtime['nasm'], controls=active)
    source = digest(binary)
    readings = []
    for qemu in (False, True):
        engine = 'qemu' if qemu else 'dosbox'
        executable = str(clock_runtime['executable']) if qemu else dosbox
        options = (launch_options(clock_runtime, disk, qemu_clock='virtual', qemu_retrace='precise',
                                  spatial_mode='physical', fair_play=True)
                   if qemu else {'backend': 'dosbox'})
        with Project.create(tmp_path / (engine + '.fdb'), binary, image='com') as project:
            project.analyze(max_instructions=4096)
            with project.debugger(executable, game, **options) as debug:
                if qemu:
                    owner = debug.vm.process
                    info = debug.dos_process_info()
                    _park(debug, com_address(info, ready), qemu=True)
                    _settle_boot_events(debug)
                    debug.video_frame_start()
                    assert debug.video_frame_advance()['advance_completed']
                    sample = debug.observe_int33_mouse()
                    raster = sample['raster']
                    shot = debug.capture_video_frame('modal.png', stream=raster['stream'],
                                                     frame_id=raster['frame_id'])
                    args = dict(delivery='observed-int33', session_id=raster['session_id'],
                                mode_id=raster['mode_id'], frame_id=raster['frame_id'], position_cursor=True)
                    mode = raster['mode_id']
                else:
                    owner = debug.rpc.process
                    _park(debug, debug.static_base + ready - 0x100, qemu=False)
                    debug.run(guest_ms=70, timeout_ms=5000, fast_forward=True)
                    shot = debug.screenshot('modal.png')
                    mode, args = shot['metadata']['mode_id'], {}
                scene = project.debug_save_scene('room', _two_controls(shot['artifact'], mode))
                args.update(scene=scene['id'], object='door', handle_popups=True, slice_ms=20)
                if active == 'both':
                    with pytest.raises(ValueError, match='ambiguous'):
                        debug.scene_click(**args)
                    if qemu:
                        assert debug.clock_observe()['virtual_ns'] == sample['clock']['virtual_ns']
                        assert debug.observe_int33_mouse()['position'] == sample['position']
                else:
                    result = debug.scene_click(**args)
                    assert result['complete'] and result['status'] == 'matched'
                    if qemu:
                        assert result['popup']['name'] == active and result['popup']['complete']
                        stored = project.debug_scene_observation(result['popup']['observation'])['result']
                        assert stored['handler_name'] == active and stored['after']['handlers'] == []
                if qemu:
                    data = read_bytes(debug, com_address(info, report), 18)
                    assert not debug.input_state()['leases'] and not debug.input_state()['pending_edges']
                else:
                    data = bytes.fromhex(debug.memory(debug.static_base + report - 0x100, length=18)['hex'])
                readings.append(struct.unpack('<9H', data))
            assert owner.poll() == 0
        assert digest(binary) == source and digest(disk['image']) == disk['prepared_sha256']
    expected = {'continue': EXPECTED, 'retry': (4, 314, 87, 314, 87, 340, 96, 340, 96), 'both': (0,) * 9}
    assert readings[0] == readings[1] == expected[active]
    record_property('application_sha256', source)
    record_property('guest_edges', json.dumps(readings[1]))
