"""One shared client and original guest INT33 reads on both local runtimes."""
import struct

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import digest
from test_qemu_clock_budget_native import clock_disk, clock_runtime
from test_qemu_dos_mouse_coordinate_native import _park, _settle_boot_events, coordinate_fixture
from test_qemu_dos_mouse_native import mouse_inputs
from test_qemu_dos_process_native import com_address, launch_options
from test_qemu_dosbox_parity_native import _exit_code, _owned_process


def _exercise(debug, offsets, qemu):
    if qemu:
        info = debug.dos_process_info()
        locations = {name: com_address(info, offset) for name, offset in offsets.items()}
        methods = debug.call('agent.capabilities')['input']['mouse_rpc']
        assert set(methods) == {'input.mouse.' + k for k in ('state', 'move', 'button')}
    else:
        locations = {name: debug.static_base + offset - 0x100 for name, offset in offsets.items()}

    def park(name):
        _park(debug, locations[name], qemu=qemu)

    def sample(name):
        view = {'space': 'physical'} if qemu else {}
        data = debug.memory(locations[name], length=6, **view)
        return struct.unpack('<HHH', bytes.fromhex(data['hex']))

    rows = {}
    def observe(name):
        result = debug.call('input.mouse.state', dict(session_id=debug.session_id))
        m = result['mouse']
        assert (m['x'], m['y'], m['buttons']) == sample(name)
        assert not m['release_pending']
        if qemu:
            assert m['source_pixel'] == [m['x'] // 2, m['y']]
            assert result['observation']['authority']['complete']
            assert result['observation']['vector_authority']['complete']
        rows[name] = sample(name)
        return result

    def send(method, **params):
        if qemu:
            selector = debug.call('input.mouse.state')
        else:
            selector = debug.screenshot()['metadata']
        response = debug.call('input.mouse.' + method, dict(
            session_id=debug.session_id, mode_id=selector['mode_id'], frame_id=selector['frame_id'], **params))
        assert response['accepted'] and response['delivery'] == 'queued'
        assert response['session_id'] == debug.session_id
        if qemu:
            assert response['guest_consumed'] is None and response['pending_edges']
        return response

    park('ready')
    if qemu:
        _settle_boot_events(debug)
        with pytest.raises(ValueError, match='active retained source raster'):
            debug.call('input.mouse.state')
        debug.video_frame_start()
        assert debug.video_frame_advance()['advance_completed']
        old = observe('origin')
        assert debug.video_frame_advance()['advance_completed']
        stale = dict(session_id=debug.session_id, mode_id=old['mode_id'], frame_id=old['frame_id'])
        with pytest.raises(ValueError, match='STALE_FRAME'):
            debug.call('input.mouse.move', dict(stale, x=160, y=90))
        assert debug.input_state()['pending_edges'] == 0
    else:
        debug.run(guest_ms=75, timeout_ms=5000, fast_forward=True)
    observe('origin')
    motion = send('move', x=160, y=90)
    if qemu:
        assert motion['native_result']['counts'] == [2, 4]
        with pytest.raises(ValueError, match='neutral owned input queue'):
            send('button', button='left', pressed=True)
    park('motion_landed')
    landed = debug.call('input.mouse.state')['mouse']
    assert (landed['x'], landed['y'], landed['buttons']) == (320, 90, 0)
    for name, button, pressed, stop in [
            ('left_press', 'left', True, 'pressed'), ('clip_origin', 'left', False, 'clip_ready'),
            ('right_press', 'right', True, 'clipped'), ('right_release', 'right', False, 'done')]:
        result = send('button', button=button, pressed=pressed)
        if qemu and not pressed:
            assert result['mouse']['release_pending']
        park(stop)
        observe(name)
    if qemu:
        park('alternate_vector')
        with pytest.raises(ValueError, match='resident dispatcher bytes differ'):
            debug.call('input.mouse.state')
        assert debug.input_state()['pending_edges'] == 0
    park('stationary_ready')
    observe('stationary_origin')
    send('button', button='left', pressed=True)
    park('stationary_pressed')
    observe('stationary_press')
    send('button', button='left', pressed=False)
    park('stationary_done')
    observe('stationary_release')
    if qemu:
        park('mode12_ready')
        with pytest.raises(ValueError):
            debug.call('input.mouse.state')
        assert not debug.input_state()['leases']
    result = debug.run(timeout_ms=5000, **({} if qemu else {'fast_forward': True}))
    assert _exit_code(result, qemu=qemu) == 42
    return rows


def test_paired_live_driver_and_guest_mouse_observations(
        tmp_path, clock_runtime, clock_disk, mouse_inputs, record_property):
    dosbox, baseline, binary, code, offsets = coordinate_fixture(tmp_path, clock_runtime, clock_disk, mouse_inputs)
    for label, path in [('source', binary), ('driver', mouse_inputs['driver']), ('dosbox', dosbox),
                        ('qemu', clock_runtime['executable']), ('freedos', clock_disk['image'])]:
        record_property(label + '_sha256', digest(path))
    observed = []
    with Project.create(tmp_path / 'client.fdb', binary, image='com') as project:
        project.analyze(max_instructions=4096)
        for qemu in (False, True):
            exe = clock_runtime['executable'] if qemu else dosbox
            options = launch_options(clock_runtime, baseline, qemu_clock='virtual',
                                     qemu_retrace='precise') if qemu else {}
            with project.debugger(str(exe), tmp_path, **options) as debug:
                owner = _owned_process(debug, qemu=qemu)
                observed.append(_exercise(debug, offsets, qemu))
            assert owner.poll() == 0
    assert observed[0] == observed[1] == dict(
        origin=(318, 88, 0), left_press=(320, 90, 1), clip_origin=(320, 90, 0),
        right_press=(320, 90, 2), right_release=(320, 90, 0), stationary_origin=(300, 80, 0),
        stationary_press=(300, 80, 1), stationary_release=(300, 80, 0))
    assert binary.read_bytes() == code and digest(clock_disk['image']) == clock_disk['prepared_sha256']
    record_property('matched_mouse_stops', len(observed[0]))
