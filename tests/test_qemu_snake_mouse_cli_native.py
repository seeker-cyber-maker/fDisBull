"""Use a fresh installed server to resume an original game's mouse controls."""
import struct
import time

from fdisbull.project import Project
from support.dos_process_fixture import digest
from support.qemu_dos_mouse_fixture import CTMOUSE_SHA256, prepare_mouse_disk
from test_qemu_clock_budget_native import clock_disk, clock_runtime
from test_qemu_dos_mouse_native import mouse_inputs
from test_qemu_dos_workloads_native import SNAKE, SNAKE_SHA
from test_qemu_game_cli_native import _end, _number, _server
from test_qemu_snake_mouse_native import _STEP


def _game(call, run):
    process = call('debug-dos-process', run=run)
    assert process['state'] == 'active'
    base = _number(process['source_mapping']['runtime_base'])
    address = base + 0x7a0 + 0x4b0
    reply = call('debug-memory', run=run, address=hex(address), space='physical', length=36)
    v = struct.unpack('<18H', bytes.fromhex(reply['hex']))
    assert v[3] == v[11] == 1 and v[8] == 0  # paused, mouse present, no keys
    return dict(score=v[5], ticks=v[7], events=v[9], buttons=v[15], position=[v[16], v[17]])


def _run(call, run, ms):
    advance = call('debug-clock-advance', run=run, delta_ns=ms * 1_000_000, timeout_ms=10000)
    assert advance['clock_budget']['deadline_reached']
    return advance


def _new_stream(call, run):
    start = call('debug-video-frame-start', run=run)
    assert call('debug-video-frame-advance', run=run)['advance_completed']
    observed = call('debug-mouse-observe-int33', run=run)
    assert observed['raster']['stream'] == start['stream']
    assert observed['driver']['sha256'] == CTMOUSE_SHA256
    return observed


def _passive_steps(call, request, path, run, observed):
    # Take one bounded step and check the driver. A saved script observes a
    # new frame itself and queues the next packet. Neither action executes.
    x, y = _STEP
    raster = observed['raster']
    goal = dict(x=x // 2, y=y, stream=raster['stream'], frame_id=raster['frame_id'])
    refused = request('debug-mouse-move-int33', project=str(path), run=run, **goal)
    assert not refused['ok'] and 'at most four' in refused['error']['message']
    assert not call('debug-input-state', run=run)['pending_edges']
    queued = call('debug-mouse-move-int33', run=run, **goal, step_toward=True)
    assert queued['partial_packet'] and queued['guest_consumed'] is None
    still = call('debug-mouse-observe-int33', run=run)
    assert still['position'] == observed['position'] and still['clock'] == observed['clock']
    _run(call, run, 50)
    moved = call('debug-mouse-observe-int33', run=run)
    assert moved['position'] == queued['expected_position'] != observed['position']
    assert moved['raster']['frame_id'] > raster['frame_id']
    stale = request('debug-mouse-move-int33', project=str(path), run=run, **goal, step_toward=True)
    assert not stale['ok'] and 'retained' in stale['error']['message']
    assert not call('debug-input-state', run=run)['pending_edges']
    script = dict(format='fdisbull-script-1', backend='qemu-dos', steps=[
        {'op': 'mouse.observe-int33', 'as': 'sample'},
        dict(op='mouse.move-int33', x=x // 2, y=y, stream='$sample.raster.stream',
             frame_id='$sample.raster.frame_id', step_toward=True)])
    saved = call('debug-save-script', name='move-once.json', script=script)
    report = call('debug-script', run=run, script_id=saved['script_id'], timeout_ms=8000)
    assert report['ok'] and report['completed_steps'] == 2, report['error']
    sample, step = [s['result'] for s in report['steps']]
    assert sample['position'] == moved['position'] and step['partial_packet']
    assert call('debug-mouse-observe-int33', run=run)['clock'] == moved['clock']
    _run(call, run, 50)
    result = call('debug-mouse-observe-int33', run=run)
    assert result['position'] == step['expected_position'] != moved['position']
    assert _game(call, run)['position'] == result['position']
    return result


def _step(call, run, observed, count):
    x, y = _STEP
    before = _game(call, run)
    assert before['events'] == before['ticks'] == count - 1
    raster = observed['raster']
    ids = {name: raster[name] for name in ('session_id', 'mode_id', 'frame_id')}
    result = call('debug-click', run=run, x=x // 2, y=y, button='left', delivery='observed-int33',
                  hold_ms=120, timeout_ms=30000, **ids)
    assert result['target_landing']['position'] == [x, y]
    assert not result['complete'] and result['outcome'] == 'observation_refused'
    assert result['next_action'] == 'release_owned_button'
    detail = result['click']
    assert detail['stage'] == 'press'
    assert detail['observation_refusal']['code'] == 'no_completed_source_raster'
    assert detail['observation_refusal']['raster_state'] == 'invalidated'
    assert detail['observation_refusal']['raster_reason'] == 'configuration-changed'
    frame = call('debug-video-frame-observe', run=run)
    assert frame['state'] == 'invalidated' and frame['native']['reason'] == 'configuration-changed'
    held = _game(call, run)
    assert held == dict(events=count, ticks=count, score=0, position=[x, y], buttons=1)
    state = call('debug-input-state', run=run)
    assert not state['pending_edges'] and list(state['leases']) == [detail['lease']]
    call('debug-mouse-button-up', run=run, lease=detail['lease'])
    _run(call, run, 300)
    state = call('debug-input-state', run=run)
    assert not state['pending_edges'] and not state['leases']
    assert _game(call, run) == dict(held, buttons=0)
    current = _new_stream(call, run)
    assert current['raster']['stream'] != raster['stream']
    assert current['buttons'] == 0 and current['position'] == [x, y]
    for edge in ('press', 'release'):
        prior = observed['button_edges'][edge]['left']
        actual = current['button_edges'][edge]['left']
        assert actual == dict(count=prior['count'] + 1, last_position=[x, y])
    return current


def test_json_snake_one_press_per_redraw_and_new_owner_after_resume(
        tmp_path, clock_runtime, clock_disk, mouse_inputs, record_property):
    disk = prepare_mouse_disk(clock_disk['image'], tmp_path / 'mouse.img',
                              mouse_inputs['driver'], clock_runtime['mcopy'])
    game = tmp_path / 'game'
    game.mkdir()
    source = game / SNAKE.name
    source.write_bytes(SNAKE.read_bytes())
    assert digest(source) == SNAKE_SHA
    database = tmp_path / 'snake.fdb'
    with Project.create(database, source, image='mz') as project:
        project.analyze(max_instructions=6000)
    options = dict(backend='qemu-dos', executable=str(clock_runtime['executable']), game_dir=str(game),
        dos_boot_image=str(disk['image']), dos_startup_batch='FDAUTO.BAT',
        dos_mcopy=str(clock_runtime['mcopy']), qemu_clock='virtual', qemu_retrace='precise',
        qemu_checkpoint_tool=str(mouse_inputs['checkpoint']), qemu_transport='pipe',
        qemu_firmware=str(clock_runtime['firmware']), boot_timeout_ms=60000)
    retained = []
    with _server(database, tmp_path / 'first.log', retained) as (call, request):
        run = call('debug-launch', **options)['run']
        _run(call, run, 400)
        # Let the boot RTC_CHANGE coalescing window expire without running the guest.
        time.sleep(1.1)
        call('debug-clock-observe', run=run)
        initial = _new_stream(call, run)
        ready = _passive_steps(call, request, database, run, initial)
        first = _step(call, run, ready, 1)
        stopped = _game(call, run)
        call('debug-video-frame-stop', run=run)
        saved = call('debug-save-anchor-stone', run=run, name='mouse-at-one.qcow2')
        _end(call, run)
    with _server(database, tmp_path / 'second.log', retained) as (call, request):
        current = call('debug-launch', **options)['run']
        assert current != run
        recovered = call('debug-load-anchor-stone', run=current, artifact=saved['artifact'])
        assert recovered['source_binding_restored'] and recovered['artifact'] == saved['artifact']
        assert _game(call, current) == stopped
        fresh = _new_stream(call, current)
        assert fresh['raster']['stream'] != first['raster']['stream']
        for key in ('position', 'buttons', 'button_edges'):
            assert fresh[key] == first[key]
        old = request('debug-mouse-observe-int33', project=str(database), run=current,
                      stream=first['raster']['stream'], frame_id=first['raster']['frame_id'])
        assert not old['ok'] and 'retained' in old['error']['message']
        _step(call, current, fresh, 2)
        call('debug-video-frame-stop', run=current)
        call('debug-keyboard-press', run=current, key='escape', hold_ms=80, gap_ms=80)
        ended = call('debug-run', run=current, timeout_ms=10000)
        assert ended['outcome'] == 'guest_exit' and ended['process']['termination']['code'] == 0
        _end(call, current)
        history = call('debug-runs')['runs']
        assert {r['id'] for r in history} == {run, current} and len(history) == 2
        assert all(r['ended'] and r['metadata']['source_sha256'] == SNAKE_SHA for r in history)
    assert digest(source) == digest(SNAKE) == SNAKE_SHA
    assert digest(clock_disk['image']) == clock_disk['prepared_sha256']
    assert digest(disk['image']) == disk['prepared_sha256']
    assert digest(mouse_inputs['driver']) == CTMOUSE_SHA256
    record_property('source_sha256', SNAKE_SHA)
    record_property('qemu_sha256', digest(clock_runtime['executable']))
    record_property('driver_sha256', CTMOUSE_SHA256)
    record_property('mouse_image_sha256', disk['prepared_sha256'])
    record_property('mouse_checkpoint_sha256', saved['sha256'])
    record_property('controller_count', 2)
    record_property('released_after_redraw', 2)
    record_property('stale_mouse_refusals', 2)
    record_property('retained_click_replies', retained.count('debug-click'))
    record_property('source_steps', 2)
    record_property('game_exit_code', 0)
