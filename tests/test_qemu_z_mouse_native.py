"""Opt-in physical DOS mouse input on the QEMU controller."""
from contextlib import contextmanager
import os
import struct

import pytest

from fdisbull.project import Project
from fdisbull.z_controller import ZController
from support.dos_process_fixture import assemble, digest
from support.qemu_dos_mouse_fixture import prepare_mouse_disk
from test_qemu_clock_budget_native import clock_disk, clock_runtime
from test_qemu_dos_mouse_coordinate_native import _CLICK_ASSEMBLY, _park, _settle_boot_events
from test_qemu_dos_mouse_native import mouse_inputs
from test_qemu_dos_process_native import com_address
from test_qemu_dos_workloads_native import SNAKE, SNAKE_SHA
from test_qemu_snake_mouse_native import _sample, _STEP
from test_z_session_exchange import op


@pytest.fixture
def mouse_controller(tmp_path, request):
    if os.environ.get('FDISBULL_REQUIRE_QEMU_Z_MOUSE') != '1':
        pytest.skip('Select the QEMU controller mouse checks')
    assert request.config.getoption('--require-qemu-games') and request.config.option.maxfail == 1
    assert os.environ['FDISBULL_REQUIRE_QEMU_MOUSE'] == os.environ['FDISBULL_REQUIRE_QEMU_CLOCK'] == '1'
    runtime = request.getfixturevalue('clock_runtime')
    disk = request.getfixturevalue('clock_disk')
    inputs = request.getfixturevalue('mouse_inputs')
    baseline = prepare_mouse_disk(disk['image'], tmp_path / 'mouse.img', inputs['driver'], runtime['mcopy'])

    @contextmanager
    def opened(name, code):
        directory = tmp_path / 'game'
        directory.mkdir()
        program = directory / name
        program.write_bytes(code)
        db = tmp_path / 'case.fdb'
        actions = tmp_path / 'actions.py'
        actions.write_text('ACTIONS = {}\n')
        with Project.create(db, program, **({'image': 'com'} if name.endswith('.COM') else {})) as project:
            project.analyze(max_instructions=6000)
        options = dict(backend='qemu-dos', dos_boot_image=str(baseline['image']), dos_mcopy=str(runtime['mcopy']),
                       qemu_transport='pipe', qemu_firmware=str(runtime['firmware']), qemu_clock='virtual',
                       qemu_retrace='precise', qemu_checkpoint_tool=inputs['checkpoint'], boot_timeout_ms=60000)
        with ZController.open(db, str(runtime['executable']), directory, actions, debugger_options=options) as ctl:
            owner = ctl.ctx.d.vm.process
            yield ctl
        assert owner.poll() == 0
        assert program.read_bytes() == code and digest(disk['image']) == baseline['source_sha256']
        assert digest(baseline['image']) == baseline['prepared_sha256']

    return opened, runtime['nasm']


def _invoke(ctl, verb, **params):
    response = ctl.handle(op(verb, **params))
    assert response['ok'], (verb, response.get('error'), response.get('unconfirmed_click'))
    return response['result']


def _raster(ctl):
    _invoke(ctl, 'session-raster', op='start')
    advance = _invoke(ctl, 'session-raster', op='advance')
    assert advance['advance_completed'] and advance['completed_source_raster'], advance
    observed = _invoke(ctl, 'session-raster', op='observe')
    assert observed['frame_id'] == advance['frame_id']
    assert (observed['width'], observed['height']) == (320, 200)
    return observed


@pytest.mark.parametrize('interrupt', [False, True])
def test_qualified_cell_click_or_explicit_button_release(tmp_path, mouse_controller, interrupt, record_property):
    opened, nasm = mouse_controller
    code = assemble(tmp_path, 'z-click', '%define CASE 0\n' + _CLICK_ASSEMBLY, nasm)
    ready, pressed, _ = struct.unpack('<3H', code[-6:])
    with opened('CLICK.COM', code) as ctl:
        debug = ctl.ctx.d
        info = debug.dos_process_info()
        _park(debug, com_address(info, ready), qemu=True)
        _settle_boot_events(debug)
        start = _raster(ctl)
        listing = _invoke(ctl, 'list')
        assert 'session-click' in listing['builtins'] and 'session-raster' in listing['builtins']
        before = debug.observe_int33_mouse()
        params = dict(x=160, y=90, cell_grid=[320, 200], button='left', hold_ms=15)
        assert not ctl.handle(op('session-click', **params))['ok']
        assert debug.observe_int33_mouse()['clock'] == before['clock']
        assert not debug.input_state()['pending_edges']
        params['delivery'] = 'observed-int33'
        if interrupt:
            point = debug.breakpoint(com_address(info, pressed))['breakpoint_id']
            steps = [op('session-click', **params), op('session-press', key='b')]
            _invoke(ctl, 'capture-action', name='click-and-key', steps=steps)
            reply = ctl.handle(op('click-and-key'))
            assert not reply['ok'] and reply['recipe_progress'][0]['active_step'] == 0, reply
            click = reply['unconfirmed_click']
            assert click['outcome'] == 'competing_stop' and not click['complete'], click
            assert click['click']['press']['breakpoints'] == [point]
            assert click['next_action'] == 'release_owned_button'
            assert not ctl.handle(op('session-release', button='right'))['ok']
            assert not debug.input_state()['pending_edges'] and len(debug.input_state()['leases']) == 1
            debug.delete_breakpoint(point)
            assert _invoke(ctl, 'session-release', button='left')['releases_queued'] == 1
            assert not ctl.handle(op('session-release', button='left'))['ok']
            assert _invoke(ctl, 'run', guest_ms=100)['outcome'] == 'guest_time'
        else:
            click = _invoke(ctl, 'session-click', **params)
            assert click['complete'] and click['effect'] == 'press_and_release_observed'
            assert click['click']['verified_hold_ns'] >= 15_000_000
            assert click['click']['press']['observed_edge_at_target']
            assert click['click']['release']['observed_edge_at_target']
        assert click['position'] == [320, 90]
        assert click['frame']['frame_id'] == click['frame_id'] == start['frame_id']
        assert click['frame']['mode_id'] == click['mode_id']
        assert 'lease' not in click['click']
        assert not debug.input_state()['pending_edges'] and not debug.input_state()['leases']
        after = debug.observe_int33_mouse()
        assert after['buttons'] == 0
        for phase in ('press', 'release'):
            assert after['button_edges'][phase]['left']['count'] == before['button_edges'][phase]['left']['count'] + 1
        record_property('driver_edges', '1,1')
        record_property('outcome', click['outcome'])
        _invoke(ctl, 'session-raster', op='stop')


def test_controller_snake_redraw_preserves_a_single_mouse_step(mouse_controller, record_property):
    opened, _ = mouse_controller
    assert digest(SNAKE) == SNAKE_SHA
    with opened('SNAKE.EXE', SNAKE.read_bytes()) as ctl:
        debug = ctl.ctx.d
        assert _invoke(ctl, 'run', guest_ms=400)['outcome'] == 'guest_time'
        _settle_boot_events(debug)
        start = _raster(ctl)
        driver = debug.observe_int33_mouse()
        before = _sample(debug, True)
        assert before['events'] == before['keys'] == before['buttons'] == before['state']['tick_count'] == 0
        x, y = _STEP
        reply = ctl.handle(op('session-click', x=x // 2, y=y, cell_grid=[320, 200], button='left',
                              delivery='observed-int33', hold_ms=120, timeout_ms=30000))
        assert not reply['ok'], reply
        action = reply['unconfirmed_click']
        assert action['frame_id'] == start['frame_id'] and action['position'] == [x, y], action
        assert action['complete'] is False and action['outcome'] == 'observation_refused', action
        assert action['next_action'] == 'release_owned_button'
        assert action['click']['refusal'] == 'no_completed_source_raster'
        assert action['click']['guest_consumed'] is None
        held = _sample(debug, True)
        assert held['events'] == held['buttons'] == held['state']['tick_count'] == 1
        assert held['position'] == _STEP and held['keys'] == 0
        assert held['state']['cells'] == [309, 308, 307]
        invalid = _invoke(ctl, 'session-raster', op='observe')
        assert invalid['state'] == 'invalidated' and invalid['reason'] == 'configuration-changed'
        assert _invoke(ctl, 'session-release', button='left')['releases_queued'] == 1
        assert _invoke(ctl, 'run', guest_ms=300)['outcome'] == 'guest_time'
        assert not debug.input_state()['pending_edges'] and not debug.input_state()['leases']
        assert _sample(debug, True) == dict(held, buttons=0)
        new = _raster(ctl)
        assert new['stream_generation'] != start['stream_generation']
        after = debug.observe_int33_mouse()
        assert after['buttons'] == 0 and after['position'] == [x, y]
        for edge in ('press', 'release'):
            assert after['button_edges'][edge]['left']['count'] == driver['button_edges'][edge]['left']['count'] + 1
        _invoke(ctl, 'session-raster', op='stop')
        record_property('source_sha256', SNAKE_SHA)
        record_property('driver_edges', '1,1')
        record_property('guest_mouse_events', held['events'])
        record_property('guest_ticks', held['state']['tick_count'])
        record_property('outcome', action['outcome'])
    assert digest(SNAKE) == SNAKE_SHA
