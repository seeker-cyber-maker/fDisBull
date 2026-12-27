"""Opt-in saved scripts with independent DOS IRQ1, timer and INT33 witnesses."""
import struct

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import assemble
from support.qemu_dos_mouse_fixture import prepare_mouse_disk
from test_qemu_clock_budget_native import clock_disk, clock_runtime
from test_qemu_dos_mouse_coordinate_native import _park, _settle_boot_events
from test_qemu_dos_mouse_native import mouse_inputs
from test_qemu_dos_process_native import com_address, launch_options, read_bytes
from test_qemu_scene_act_native import definition, launch, state, PRESS
from test_qemu_scene_interaction_native import PROGRAM, definition as frame_definition
from test_qemu_scene_script import steps, saved
from test_qemu_spatial_actions_native import fields, spatial, travel, predicate
from test_qemu_text import author


@pytest.mark.parametrize('route', ['text', 'workflow', 'spatial-action', 'assisted-travel'])
def test_native_saved_route(tmp_path, clock_runtime, clock_disk, route):
    with launch(tmp_path, clock_runtime, clock_disk) as fixture:
        project, debug = fixture['project'], fixture['debug']
        scene = project.debug_save_scene('actor', definition())
        if route == 'assisted-travel':
            debug.spatial_policy('assisted')
            plan = travel(scene, fields(), ord('M'), dict(binding='action-state', offset=4, type='u16', value=3))
            plan['until'] = {'all': [plan['until'], predicate('ticks', 0, 'gt')]}
            route_steps = [dict(op=route, plan=plan)]
        else:
            debug.spatial_policy('physical', fair_play=True)
            if route == 'spatial-action':
                route_steps = [dict(op=route, **spatial(project, scene, fields(), ord('M'), PRESS, guest=500))]
            else:
                root = tmp_path / 'resources'
                workflow, projection = author(project, root, scene)
                route_steps = steps(root, workflow, projection, route)
        report = saved(project, debug, *route_steps)
        assert report['ok'] and report['completed_steps'] == len(route_steps), report['error']
        live = state(debug, fixture['bound'])
        if route == 'assisted-travel':
            assert live['ticks'] > 0 and live['position'] == 3 and live['count'] == live['held'] == 0
        else:
            assert live['makes'] == live['breaks'] == 1 and live['held'] == 0
            assert live['count'] == 2 and live['edges'].startswith('1e9e') and live['position'] > 0


@pytest.mark.parametrize('case', ['parked', 'move', 'interrupt'])
def test_native_saved_navigation_click(tmp_path, clock_runtime, clock_disk, mouse_inputs, case):
    baseline = prepare_mouse_disk(clock_disk['image'], tmp_path / 'boot.img',
                                  mouse_inputs['driver'], clock_runtime['mcopy'])
    source = PROGRAM
    if case != 'parked':
        from test_qemu_scene_position_native import PROGRAM as motion_program
        source = '%define DISABLE 0\n' + motion_program
    code = assemble(tmp_path, 'scene-script', source, clock_runtime['nasm'])
    ready, travel_point, report_address = struct.unpack('<3H', code[-6:])
    binary = tmp_path / 'SCENE.COM'
    binary.write_bytes(code)
    options = launch_options(clock_runtime, baseline, qemu_clock='virtual', qemu_retrace='precise',
                             spatial_mode='physical', fair_play=True)
    with Project.create(tmp_path / 'scene.fdb', binary, image='com') as project:
        project.analyze(max_instructions=4096)
        with project.debugger(str(clock_runtime['executable']), tmp_path, **options) as debug:
            _park(debug, com_address(debug.dos_process_info(), ready), qemu=True)
            _settle_boot_events(debug)
            debug.video_frame_start()
            assert debug.video_frame_advance()['advance_completed']
            raster = debug.observe_int33_mouse()['raster']
            capture = debug.capture_video_frame('reference.png', stream=raster['stream'],
                                                frame_id=raster['frame_id'])
            doc = frame_definition(capture['artifact'], raster['mode_id'])
            doc['objects'][0].update(guest_ms=1000, timeout_ms=15000,
                outcome={'not': {'pixels': {'samples': [dict(x=3, y=1, rgb=[0, 0, 0])]}}})
            options = {}
            if case != 'parked':
                doc['objects'][0].update(guest_ms=1500, timeout_ms=30000, point=[170, 96],
                                         area=dict(rect=[169, 95, 172, 98]))
                options['position_cursor'] = True
            if case == 'interrupt':
                point = debug.breakpoint(com_address(debug.dos_process_info(), travel_point))
            scene = project.debug_save_scene('room', doc)['id']
            report = saved(project, debug,
                dict(op='scene-navigation', scene=scene, point=[4, 4]),
                dict(op='scene-click', scene=scene, object='door', delivery='observed-int33',
                     session_id=raster['session_id'], mode_id=raster['mode_id'],
                     frame_id=raster['frame_id'], slice_ms=20, **options),
                dict(op='assert', value=1, equals=1))
            assert report['ok'] == (case != 'interrupt'), report['error']
            assert report['steps'][0]['result']['classification'] == 'blocked'
            click = report['steps'][1]['result']
            if case == 'interrupt':
                assert len(report['steps']) == 2 and click['status'] == 'stopped'
                assert click['stop']['session']['stop_reason']['breakpoint_ids'] == [point['breakpoint_id']]
                assert click['input'] is None and len(click['positioning']['steps']) == 2
                debug.delete_breakpoint(point['breakpoint_id'])
            else:
                assert click['input']['effect'] == 'press_and_release_observed'
                assert click['after']['frame']['frame_id'] > raster['frame_id']
                assert click['after']['predicate_matched'] is True
            if case != 'parked':
                live = read_bytes(debug, com_address(debug.dos_process_info(), report_address), 14)
                expected = (326, 92, 0, 0, 0, 0, 0) if case == 'interrupt' else (340, 96, 340, 96, 340, 96, 2)
                assert struct.unpack('<7H', live) == expected
            assert not debug.input_state()['leases']
            process = debug.vm.process
        assert process.poll() is not None
    assert binary.read_bytes() == code
