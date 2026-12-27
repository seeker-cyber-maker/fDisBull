"""Compare a game update and the subsequent redraw across both DOS engines."""
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import struct

from PIL import Image
import pytest

from fdisbull.project import Project
from fdisbull.screenshot_hooks import ScreenshotHookError
from support.dos_process_fixture import digest
from test_qemu_clock_budget_native import clock_disk, clock_runtime
from test_qemu_dos_mouse_coordinate_native import _settle_boot_events
from test_qemu_dos_process_native import launch_options
from test_qemu_dos_workloads_native import (
    SNAKE, SNAKE_SHA, _base, _exit, _physical, _press, _read, _snake_park,
    _snake_queue, _snake_send, _snake_state, _tree,
)
from test_qemu_dosbox_parity_native import _owned_process


# SNAKE.MAP places RENDER_FRAME at 0000:05ED and DGROUP at 007Ah.
# The original source paints 7x7 rectangles in an 8x8 grid below the HUD.
_DGROUP = 0x7A0
_RENDER = 0x5ED
_RASTERS = 12
_FIELD = (8, 24, 248, 184)
_INITIAL = dict(cells=[308, 307, 306], snake_length=3, direction=1, pending_direction=1,
                paused=1, game_status=0, score=0, rng_seed=4660, tick_count=0,
                food_cell=312, turn_queued=0)
_MOVED = dict(_INITIAL, cells=[309, 308, 307], tick_count=1)


def _field(state):
    result = bytearray(240 * 160)
    for cell, index in [(state['food_cell'], 12), (state['cells'][0], 10),
                        *((n, 2) for n in state['cells'][1:])]:
        y, x = divmod(cell, 30)
        for row in range(y * 8, y * 8 + 7):
            start = row * 240 + x * 8
            result[start:start + 7] = bytes([index]) * 7
    return bytes(result)


def _pointer(debug, qemu):
    # DGROUP:04C6 MOUSE_PRESENT, then the shell's buttons, x and y after
    # LAST_TICK. This profile has no mouse on the FreeDOS boot disk.
    present, = struct.unpack('<H', _read(debug, _DGROUP + 0x4c6, 2, qemu=qemu))
    assert present == int(not qemu)
    if not present:
        return None
    buttons, x, y = struct.unpack('<3H', _read(debug, _DGROUP + 0x4ce, 6, qemu=qemu))
    assert buttons == 0 and x < 320 and y < 200
    # The reference driver's 640 / 320 ratio applies even after the game
    # narrows the reported horizontal coordinates with INT 33h function 7.
    return x // 2, y


def _board_hash(field, state, pointer):
    expected = _field(state)
    if pointer is not None:
        x, y = pointer[0] - _FIELD[0], pointer[1] - _FIELD[1]
        assert 0 <= x <= 240 - 16 and 0 <= y <= 160 - 16
        screen = bytearray(field)
        mask = bytearray()
        for row in range(y, y + 16):
            start = row * 240 + x
            assert expected[start:start+16] == bytes(16)
            strip = screen[start:start+16]
            assert set(strip) <= {0, 15}
            bits = sum((c == 15) << (15-i) for i, c in enumerate(strip))
            mask.extend(struct.pack('>H', bits))
            screen[start:start+16] = bytes(16)
        # Default graphics cursor in the reviewed DOSBox-X mouse driver.
        # Require the exact 16 row masks, never ignore an arbitrary rectangle.
        assert sha256(mask).hexdigest() == '4d252ce42a8e86879645bc475cf344e268150ef3a80f606fb8e0fef038efb13f'
        field = screen
    assert sum(a != b for a, b in zip(field, expected, strict=True)) == 0
    return sha256(field).hexdigest()


def _video(debug, qemu, state, pointer):
    data = _physical(debug, 0xa0000, 64000, qemu=qemu)
    assert len(data) == 64000
    field = Image.frombytes('L', (320, 200), data).crop(_FIELD).tobytes()
    return _board_hash(field, state, pointer)


def _png(project, artifact, state, pointer):
    raw, = project.db.execute('SELECT data FROM debug_artifacts WHERE id=?', (artifact,)).fetchone()
    with Image.open(BytesIO(raw)) as image:
        assert image.format == 'PNG' and image.size == (320, 200)
        rgb = image.convert('RGB')
    # Mode 13h uses six-bit DAC levels. Discard only the two low expansion
    # bits to compare color indices while keeping the full PNG digest.
    palette = {(0, 0, 0): 0, (0, 42, 0): 2, (21, 63, 21): 10, (63, 21, 21): 12, (63, 63, 63): 15}
    pixels = rgb.crop(_FIELD).tobytes()
    field = bytes(palette.get(tuple(c >> 2 for c in color), 255)
                  for color in struct.iter_unpack('BBB', pixels))
    return sha256(rgb.tobytes()).hexdigest(), _board_hash(field, state, pointer)


def _counts(debug, qemu):
    # KEY_EVENTS, MOUSE_EVENTS and FRAME_COUNT in the original data segment.
    keys, _, frames = struct.unpack('<3H', _read(debug, _DGROUP + 0x4c0, 6, qemu=qemu))
    return keys, frames


def _restart_after_draw(project, debug):
    # BIOS text output changes the VGA configuration mid-render. The old
    # observation may neither publish a partial image nor resume to clean up.
    with pytest.raises(ScreenshotHookError) as error:
        debug.screenshot('interrupted.png', advance_source_frames=_RASTERS)
    result = error.value.result
    assert not result['ok'] and result['capture'] is None
    assert [item['phase'] for item in result['errors']] == ['pre-or-capture']
    assert result['post']['ok']
    step, = result['post']['steps']
    assert result['restore'] == dict(ok=True, active=[])
    progress = result['source_preparation']
    stop = progress['interrupted']
    assert step['op'] == 'registers' and step['ok']
    assert step['result'] == stop['registers'] == debug.registers()
    assert not progress['completed'] and stop['stop_consumed'] and not stop['owner_exited']
    assert not stop['completed_source_raster'] and stop['stop_reason'] == progress['last_stop']
    fence = stop['native_advance']['fence']
    for boundary in ('observed', 'released'):
        assert fence[boundary]['state'] == 'aborted' and fence[boundary]['reason'] == 'configuration-changed'
    stale = debug.video_frame_observe()
    assert stale['state'] == 'invalidated' and stale['native']['reason'] == 'configuration-changed'
    assert not project.db.execute("SELECT 1 FROM debug_artifacts WHERE name='interrupted.png'").fetchone()
    assert _counts(debug, True) == (1, 1) and _snake_state(debug, qemu=True) == _MOVED
    # Explicit continuation to the program's next input poll, with no key
    # submitted again. This is a different observation on a new stream.
    _snake_park(debug, 0x365, qemu=True)
    assert _counts(debug, True) == (1, 2) and _snake_queue(debug, qemu=True)[2] is None
    fresh = debug.video_frame_start()
    assert fresh['stream'] != stale['stream']


def _redraw(project, debug, qemu, name):
    _snake_park(debug, _RENDER, qemu=qemu)
    assert _snake_state(debug, qemu=qemu) == _INITIAL and _counts(debug, qemu) == (0, 0)
    _snake_send(debug, 'n', qemu=qemu)
    assert _snake_queue(debug, qemu=qemu)[2] == 0x316e
    _snake_park(debug, 0x41d, qemu=qemu)
    assert _snake_queue(debug, qemu=qemu)[2] is None
    _snake_park(debug, _RENDER, qemu=qemu)
    assert _snake_state(debug, qemu=qemu) == _MOVED
    assert _counts(debug, qemu) == (1, 1)
    pointer = _pointer(debug, qemu)
    old = _video(debug, qemu, _INITIAL, pointer)

    options = dict(require_fresh_frame=not qemu, post=[dict(op='registers')], timeout_ms=15000)
    if qemu:
        _settle_boot_events(debug)
        debug.video_frame_start()
    else:
        options['pre'] = [dict(op='run', guest_ms=170, timeout_ms=10000, fast_forward=True)]
    policy = debug.screenshot_hooks(options)
    if qemu:
        _restart_after_draw(project, debug)
    image = debug.screenshot(name, **(dict(advance_source_frames=_RASTERS) if qemu else {}))
    report, meta = image['screenshot_hooks'], image['metadata']
    assert report['ok'] and report['policy'] == policy['id'] and report['capture_layers'] == []
    assert report['post']['ok'] and report['restore'] == dict(ok=True, active=[])
    full, pixels = _png(project, image['artifact'], _MOVED, pointer)
    if qemu:
        progress = report['source_preparation']
        assert len(progress['completed']) == _RASTERS and progress == meta['screenshot_hooks']['source_preparation']
        assert meta['frame_identity'] == progress['completed'][-1]['frame_identity']
        assert meta['frame']['first-sample-ns'] > progress['before']['observed_ns']
        assert meta['pixel_sha256'] == full and meta['completed_source_raster']
        assert meta['completed_guest_frame'] is None and meta['application_frame_complete'] is None
        assert debug.video_frame_stop()['state'] == 'stopped'
    else:
        assert report['pre']['ok'] and meta['frame_id'] > meta['screenshot_hooks']['before_frame_id']
    assert _counts(debug, qemu) == (1, 2) and _snake_queue(debug, qemu=qemu)[2] is None
    assert _snake_state(debug, qemu=qemu) == _MOVED
    assert _pointer(debug, qemu) == pointer
    new = _video(debug, qemu, _MOVED, pointer)
    assert new == pixels and old != new
    point = debug.breakpoint(_base(debug, qemu=qemu) + 0xcd)
    _press(debug, 'escape', qemu=qemu, terminal=True)
    assert _exit(debug, point, qemu=qemu)['exit_code'] == 0
    return image['artifact'], full, old, new, pointer


def test_original_snake_update_precedes_screenshot_hook_redraw(
        tmp_path, clock_runtime, clock_disk, record_property, pytestconfig):
    independent = pytestconfig.getoption('--require-qemu-games', default=False)
    path = os.environ.get('FDISBULL_DOSBOX')
    if independent:
        assert not path and pytestconfig.pluginmanager.hasplugin('qemu-games')
        assert clock_runtime['executable'] == Path(os.environ['FDISBULL_QEMU_DOS']).resolve(strict=True)
    elif not path:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_CLOCK') == '1':
            pytest.fail('Select a DOSBox-X reference for the paired redraw')
        pytest.skip('Select the paired DOS screenshot runtimes')
    reference = None if independent else Path(path).resolve(strict=True)
    record_property('comparison', 'qemu-only' if independent else 'paired')
    assert digest(SNAKE) == SNAKE_SHA
    directory = tmp_path / 'game'
    directory.mkdir()
    source = directory / 'SNAKE.EXE'
    source.write_bytes(SNAKE.read_bytes())
    inputs = _tree(directory)
    rows = []
    for qemu in ((True,) if independent else (False, True)):
        backend = 'qemu-dos' if qemu else 'dosbox'
        database = tmp_path / (backend + '.fdb')
        options = (launch_options(clock_runtime, clock_disk, qemu_clock='virtual', qemu_retrace='precise')
                   if qemu else dict(backend=backend))
        executable = clock_runtime['executable'] if qemu else reference
        with Project.create(database, source, image='mz') as project:
            project.analyze(max_instructions=6000)
            with project.debugger(str(executable), directory, **options) as debug:
                owner = _owned_process(debug, qemu=qemu)
                artifact, rgb, before, after, pointer = _redraw(project, debug, qemu, 'move.png')
            assert owner.poll() == 0
        with Project(database) as project:
            assert _png(project, artifact, _MOVED, pointer) == (rgb, after)
            assert project.debug_runs()['runs'][0]['ended'] is not None
        assert _tree(directory) == inputs
        rows.append((before, after))
        record_property(backend + '_pointer', str(pointer))
        record_property(backend + '_sha256', digest(executable))
        record_property(backend + '_raster_sha256', rgb)
    if not independent:
        assert len(rows) == 2 and rows[0] == rows[1]
    assert digest(source) == digest(SNAKE) == SNAKE_SHA
    assert digest(clock_runtime['boot_image']) == clock_disk['source_sha256']
    assert digest(clock_disk['image']) == clock_disk['prepared_sha256']
    record_property('source_sha256', SNAKE_SHA)
    record_property('boot_sha256', clock_disk['prepared_sha256'])
    record_property('previous_field_sha256', rows[0][0])
    record_property('redrawn_field_sha256', rows[0][1])
    record_property('key_events_before_after', '1,1')
    record_property('draw_count_before_after', '1,2')
    record_property('qemu_original_stream', 'configuration-changed, no PNG')
    record_property('qemu_resumed_frames', _RASTERS)
