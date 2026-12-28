"""One public click per button on the same Mode 13h pixel in COORD.COM.

DOSBox-X queues a guest-time release. QEMU advances through observed phases
and leaves an interrupted press to its caller. The second, right-button
request lets COORD.COM query both buttons' own INT 33h edge histories.
"""
import os
from pathlib import Path
import struct

import pytest

from fdisbull.cli import respond
from fdisbull.debugger import DebugWorkspace
from fdisbull.project import Project
from support.dos_process_fixture import digest
from support.qemu_dos_mouse_fixture import CTMOUSE_SHA256
from test_qemu_clock_budget_native import clock_disk, clock_runtime
from test_qemu_dos_mouse_coordinate_native import _park, _settle_boot_events, coordinate_fixture
from test_qemu_dos_mouse_native import mouse_inputs
from test_qemu_dos_process_native import com_address, launch_options
from test_qemu_dosbox_parity_native import _ip, _owned_process


PIXEL = (160, 90)
TARGET = (320, 90)
HOLD_MS = 80
INTERRUPTED_HOLD_MS = 300


@pytest.fixture(scope='module', autouse=True)
def require_paired_mouse(request):
    if os.environ.get('FDISBULL_REQUIRE_QEMU_MOUSE') != '1':
        pytest.skip('Select the paired native mouse profile')
    assert os.environ.get('FDISBULL_REQUIRE_QEMU_CLOCK') == '1'
    assert os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1'
    assert request.config.getoption('--require-native')
    assert request.config.option.maxfail == 1
    assert not getattr(request.config.option, 'numprocesses', None)


def _request(debug, route, button, qemu, hold_ms):
    frame = debug.call('video.screenshot', {'encoding': 'png'})
    assert (frame['width'], frame['height']) == (320, 200)
    params = dict(x=PIXEL[0], y=PIXEL[1], button=button, hold_ms=hold_ms, mode_id=frame['mode_id'])
    # Legacy click_frame captures its own frame and accepts only a mode guard.
    if qemu or route != 'debug-click-frame':
        params['frame_id'] = frame['frame_id']
    if qemu:
        params.update(session_id=frame['session_id'], delivery='observed-int33', timeout_ms=10000)
    if route == 'input.mouse.click':
        result = debug.call(route, params)
    else:
        workspace = DebugWorkspace()
        workspace.sessions[debug.run_id] = debug
        try:
            reply = respond(dict(id=1, method=route, params=dict(
                project=str(debug.project.path), run=debug.run_id, **params)), debugger=workspace)
            assert reply['ok'], (route, reply.get('error', {}).get('code'))
            result = reply['result']
        finally:
            workspace.sessions.clear()
    if route == 'debug-click-frame':
        assert result['frame_phase'] == ('before_observed_input' if qemu else 'before_queued_click')
        meta = result['frame']['metadata']
        assert meta['coordinate_grid']['target'] == list(PIXEL)
        assert (meta['mode_id'], meta['frame_id']) == (frame['mode_id'], frame['frame_id'])
        if not qemu:
            result = result['click']
    if qemu:
        assert result['delivery'] == 'observed-int33'
        assert (result['mode_id'], result['frame_id']) == (frame['mode_id'], frame['frame_id'])
        assert result['source']['session_id'] == frame['session_id'] == debug.session_id
        assert result['target_landing']['position'] == list(TARGET)
        motion = result['motion_progress']
        assert motion['planned'] == motion['attempted'] == len(motion['verified']) == int(button == 'left')
        assert motion['total_counts'] == ([2, 4] if button == 'left' else [0, 0])
        assert result['click']['button'] == button and result['click']['source_target'] == list(PIXEL)
    else:
        assert result['accepted'] and result['delivery'] == 'queued'
        _mouse_state(result['mouse'], 1 if button == 'left' else 2, pending=True)
    return result


def _mouse_state(mouse, mask, *, pending=False):
    assert (mouse['x'], mouse['y']) == TARGET
    assert mouse['buttons'] == mouse['owned_buttons'] == mask
    assert mouse['pending_release_buttons'] == (mask if pending else 0)
    assert mouse['release_pending'] is pending


def _accepted(execution, queued):
    delivery = execution['input_delivery']
    assert delivery['delivery'] == 'qmp_accepted' and delivery['pending_edges'] == 0
    assert delivery['edge_count'] == 1 and delivery['sequences'] == [queued['sequence']]


def _check_native(result, stop_phase, hold_ms):
    click = result['click']
    assert click['minimum_hold_ms'] == hold_ms
    _accepted(click['press']['execution'], click['press']['queued'])
    if stop_phase is None:
        assert result['complete'] and result['outcome'] == 'completed'
        assert result['effect'] == 'press_and_release_observed'
        assert click['release']['observed_edge_at_target']
        assert click['release']['observed']['buttons'] == 0
    else:
        assert not result['complete'] and result['outcome'] == 'competing_stop'
        assert click['stage'] == stop_phase and click[stop_phase]['observed'] is None
    if stop_phase in ('press', 'hold'):
        assert click['release'] is None and click['verified_hold_ns'] is None
        assert click['next_action'] == result['next_action'] == 'release_owned_button'
        assert click['lease_state']['make'] == 'qmp_accepted' and click['lease_state']['release'] is None
        if stop_phase == 'press':
            assert click['hold'] is None and result['effect'] == 'unconfirmed'
        else:
            assert result['effect'] == 'press_observed' and click['press']['observed_edge_at_target']
            assert click['press']['observed']['buttons'] == 1
            assert click['hold']['queued'] is None
            execution = click['hold']['execution']
            assert execution['outcome'] == 'breakpoint' and not execution['timed_out']
            assert execution.get('input_delivery') is None
            budget = execution['clock_budget']
            assert budget['start_ns'] == click['press']['observed']['clock']['virtual_ns']
            assert budget['requested_delta_ns'] == hold_ms * 1_000_000
            assert budget['deadline_reached'] is False and budget['fired_ns'] is None
            assert 0 < budget['elapsed_ns'] < budget['requested_delta_ns']
    else:
        assert click['press']['observed_edge_at_target']
        assert click['hold']['execution'].get('input_delivery') is None
        assert click['verified_hold_ns'] >= hold_ms * 1_000_000
        _accepted(click['release']['execution'], click['release']['queued'])
        assert click['lease_state'] is click['next_action'] is result['next_action'] is None
        if stop_phase == 'release':
            assert result['effect'] == 'press_observed'


def _exercise(debug, offsets, route, left_stop, qemu):
    if qemu:
        info = debug.dos_process_info()
        locations = {name: com_address(info, offset) for name, offset in offsets.items()}
    else:
        locations = {name: debug.static_base + offset - 0x100 for name, offset in offsets.items()}

    def read(name, length):
        view = {'space': 'physical'} if qemu else {}
        return bytes.fromhex(debug.memory(locations[name], length=length, **view)['hex'])

    def sample(name):
        return struct.unpack('<HHHhh', read(name, 10))

    _park(debug, locations['ready'], qemu=qemu)
    assert read('installed', 2) == b'\xff\xff'
    assert sample('origin')[:3] == (318, 88, 0)
    if qemu:
        _settle_boot_events(debug)
        debug.video_frame_start()
        assert debug.video_frame_advance()['advance_completed']
    else:
        assert debug.run(guest_ms=75, fast_forward=True, timeout_ms=5000)['outcome'] == 'guest_time'

    samples, holds, interrupted_ns = [], {}, None
    for button, mask in (('left', 1), ('right', 2)):
        if button == 'left':
            phase = left_stop
            stop = 'pressed' if phase else None
        else:
            # The timed COM leaves the vector intact for the whole right
            # release. Keep the original release breakpoint on the other COM.
            phase = None if left_stop == 'hold' else 'release'
            stop = 'done' if phase else None
        hold_ms = INTERRUPTED_HOLD_MS if phase == 'hold' else HOLD_MS
        point = debug.breakpoint(locations[stop])['breakpoint_id'] if stop else None
        assert sample(button + '_press') == sample(button + '_release') == (0,) * 5
        result = _request(debug, route, button, qemu, hold_ms)
        if qemu:
            _check_native(result, phase, hold_ms)
            holds[button] = result['click']['verified_hold_ns']
            if phase == 'hold':
                interrupted_ns = result['click']['hold']['execution']['clock_budget']['elapsed_ns']
            if stop:
                reason = result['click'][phase]['execution']['session']['stop_reason']
                assert reason['breakpoint_ids'] == [point]
        else:
            # The driver has accepted the request while the COM is still stopped.
            assert sample(button + '_press') == sample(button + '_release') == (0,) * 5
            if stop:
                run = debug.run(timeout_ms=5000, fast_forward=True)
                assert run['outcome'] == 'breakpoint' and not run['timed_out']
                assert run['session']['stop_reason']['breakpoint_id'] == point
        if stop:
            assert _ip(debug.registers()) == offsets[stop]
            assert debug.delete_breakpoint(point)['deleted']
        if phase in ('press', 'hold'):
            assert sample('left_press')[:3] == (*TARGET, 1)
            assert sample('left_release') == (0,) * 5
            _mouse_state(debug.call('input.mouse.state')['mouse'], 1, pending=not qemu)
            if qemu:
                state = debug.input_state()
                lease = result['click']['lease']
                assert state['valid'] and not state['pending_edges'] and list(state['leases']) == [lease]
                queued = debug.mouse_button_up(lease)
                assert queued['delivery'] == 'python_pending' and queued['pending_edges'] == 1
                resumed = _park(debug, locations['clip_ready'], qemu=True)
                _accepted(resumed, queued)
        if not qemu and phase != 'release':
            # Run through the one queued timer. A stop at done follows
            # the COM's release sample and precedes the vector change.
            _park(debug, locations['clip_ready' if button == 'left' else 'done'], qemu=False)
        pressed, released = sample(button + '_press'), sample(button + '_release')
        assert pressed[:3] == (*TARGET, mask) and released[:3] == (*TARGET, 0)
        assert pressed[3:] == ((2, 4) if qemu and button == 'left' else (0, 0))
        assert released[3:] == (0, 0)
        samples.extend((pressed[:3], released[:3]))
        _mouse_state(debug.call('input.mouse.state')['mouse'], 0)
        if qemu:
            state = debug.input_state()
            assert state['valid'] and not state['pending_edges'] and not state['leases']

    _park(debug, locations['edge_queries_done'], qemu=qemu)
    # The cursor has moved away. AX=5/6 must still report exactly one
    # left press, right press, left release and right release at the target.
    edges = tuple(struct.iter_unpack('<HHH', read('guest_edges', 24)))
    assert edges == ((1, *TARGET),) * 4
    return samples, edges, holds, interrupted_ns


@pytest.mark.parametrize('route', ['debug-click', 'debug-click-frame', 'input.mouse.click'])
@pytest.mark.parametrize('left_stop', [None, 'press', 'hold'], ids=['complete', 'press-stop', 'hold-stop'])
def test_paired_public_coordinate_click(tmp_path, clock_runtime, clock_disk, mouse_inputs,
                                       route, left_stop, record_property):
    executable = clock_runtime['executable']
    assert digest(Path(os.environ['FDISBULL_QEMU_DOS']).expanduser()) == digest(executable)
    dosbox, disk, binary, code, offsets = coordinate_fixture(
        tmp_path, clock_runtime, clock_disk, mouse_inputs, hold_stop=left_stop == 'hold')
    inputs = dict(source=binary, dosbox=dosbox, qemu=executable, driver=mouse_inputs['driver'],
                  freedos=clock_runtime['boot_image'], baseline=clock_disk['image'], prepared=disk['image'])
    hashes = {name: digest(path) for name, path in inputs.items()}
    assert hashes['driver'] == CTMOUSE_SHA256 and hashes['freedos'] == clock_disk['source_sha256']
    assert hashes['baseline'] == clock_disk['prepared_sha256'] == disk['source_sha256']
    assert hashes['prepared'] == disk['prepared_sha256']
    observed = []
    try:
        with Project.create(tmp_path / 'paired.fdb', binary, image='com') as project:
            project.analyze(max_instructions=4096)
            for qemu in (False, True):
                options = launch_options(clock_runtime, disk, qemu_clock='virtual',
                                         qemu_retrace='precise') if qemu else {'backend': 'dosbox'}
                owner = None
                try:
                    with project.debugger(str(executable if qemu else dosbox), tmp_path, **options) as debug:
                        owner = _owned_process(debug, qemu=qemu)
                        assert owner.poll() is None
                        observed.append(_exercise(debug, offsets, route, left_stop, qemu))
                finally:
                    if owner is not None:
                        assert owner.poll() == 0
                assert binary.read_bytes() == code
    finally:
        assert {name: digest(path) for name, path in inputs.items()} == hashes
    reference, native = observed
    assert reference[:2] == native[:2]
    assert not reference[2]
    for name, value in hashes.items():
        record_property(name + '_sha256', value)
    record_property('route', route)
    record_property('requested_pixel', ','.join(map(str, PIXEL)))
    record_property('guest_position', ','.join(map(str, native[0][0][:2])))
    record_property('guest_button_masks', ','.join(str(row[2]) for row in native[0]))
    record_property('guest_press_release_counts', ','.join(str(row[0]) for row in native[1]))
    if left_stop == 'hold':
        record_property('requested_left_hold_ms', INTERRUPTED_HOLD_MS)
        record_property('requested_right_hold_ms', HOLD_MS)
        record_property('qemu_interrupted_hold_elapsed_ns', native[3])
    else:
        record_property('requested_hold_ms', HOLD_MS)
    record_property('dosbox_release', 'queued_guest_timer')
    record_property('qemu_left', f'{left_stop}_stop_caller_release' if left_stop else 'observed_hold_and_release')
    record_property('qemu_caller_releases', int(left_stop is not None))
    record_property('qemu_right', 'observed_hold_and_release' if left_stop == 'hold' else 'observed_hold_then_release_stop')
    for button, held_ns in native[2].items():
        record_property('qemu_' + button + '_verified_hold_ns', 'unconfirmed' if held_ns is None else held_ns)
    record_property('owners_reaped', len(observed))
