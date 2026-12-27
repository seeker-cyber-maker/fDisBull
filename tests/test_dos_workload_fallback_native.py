"""Switch explicitly between two independently saved copies of the same DOS workload."""
from hashlib import sha256
import json
from pathlib import Path

from PIL import Image
import pytest

from fdisbull.project import Project
from support.dos_process_fixture import BASELINE_CONFIG, digest, prepare_dos_baseline
from test_dos_fallback_rehearsal_native import _idle_keyboard, _open, _runtime
from test_dos_game_fallback_native import _wrong_format
from test_qemu_dos_workloads_native import (
    DICE, DICE_SHA, SNAKE, SNAKE_SHA, _advance, _base, _dice_state, _exit, _frame, _launch,
    _physical, _press, _snake_state, _tree,
)


def _state(debug, snake, qemu):
    if snake:
        state = _snake_state(debug, qemu=qemu)
        pixels = _physical(debug, 0xa0000, 64000, qemu=qemu)
        # The original program draws a 244x164 border and board. The
        # MOUSE/KEYS indicator depends on whether INT 33h is installed.
        game = b''.join(pixels[y * 320 + 6:y * 320 + 250] for y in range(22, 186))
        assert len(game) == 40016 and pixels[22 * 320 + 6] == 8
        assert pixels[120 * 320 + 240] == 12
        assert pixels[(104 if state['tick_count'] == 4 else 96) * 320 + 104] == 10
    else:
        state = _dice_state(debug, qemu=qemu)
        # A text page holds a CP437 character and attribute for each cell.
        pixels = _physical(debug, 0xb8000, 4000, qemu=qemu)[::2]
        total = f"Total: {state['total']}".encode()
        score = '/'.join(map(str, state['scores'])).encode()
        assert total in pixels and b'Scorecard SUM/PAIR/FIVE (0 until scored): ' + score in pixels
        game = pixels
    return dict(state=state, screen_sha256=sha256(pixels).hexdigest(), game_sha256=sha256(game).hexdigest())


def _rendered(project, debug, root, name):
    frame = _frame(project, debug, root, name)
    with Image.open(Path(frame['output'])) as image:
        return image.size, sha256(image.convert('RGB').tobytes()).hexdigest()


def _play_to_save(debug, snake, qemu):
    _advance(debug, qemu=qemu, milliseconds=300 if snake else 750)
    if snake and not qemu:
        # Park the cursor at the top edge, outside the whole playfield.
        debug.call('input.mouse.move', dict(x=0, y=0))
        _advance(debug, qemu=False, milliseconds=120)
    for key in (('n', 'n', 'n', 'n', 'up') if snake else ('1', 'r', 'r', 'r')):
        _press(debug, key, qemu=qemu)
    if not snake:
        # Stop before the next blocking DOS read. An elapsed-time stop can
        # land in the legacy host callback instead of the application.
        offset = 0xc2
        assert DICE.read_bytes()[offset:offset + 4] == bytes.fromhex('b401cd21')
        point = debug.breakpoint(_base(debug, qemu=qemu) + offset)
        assert debug.frame_inputs([dict(key='s', pressed=True)])
        result = (debug.clock_advance(750_000_000, timeout_ms=10000) if qemu else
                  debug.run(timeout_ms=10000, guest_ms=750, fast_forward=True))
        assert result['outcome'] == 'breakpoint'
        stop = result['session']['stop_reason']
        if qemu:
            assert point['breakpoint_id'] in stop['breakpoint_ids']
        else:
            assert stop['breakpoint_id'] == point['breakpoint_id']
        assert debug.frame_inputs([dict(key='s', pressed=False)])
        debug.delete_breakpoint(point['breakpoint_id'])
        assert int(debug.registers()['instruction_pointer'], 16) == 0x100 + offset
        assert debug.keyboard_state()['keyboard']['frame_keys'] == []
    _idle_keyboard(debug, 'qemu-dos' if qemu else 'dosbox')
    result = _state(debug, snake, qemu)
    state = result['state']
    if snake:
        assert state['cells'] == [312, 311, 310, 309]
        assert state['snake_length'] == 4 and state['score'] == 1 and state['paused'] == 1
        assert state['direction'] == 1 and state['pending_direction'] == 0 and state['turn_queued'] == 1
        assert state['tick_count'] == 4 and state['rng_seed'] == 10589 and state['food_cell'] == 389
    else:
        assert state == dict(seed=58439, total=25, scores=[25, 0, 0], turn=1, rolls=1, holds=0,
                             dice=[6, 1, 4, 1, 6])
    return result


def _finish_game(debug, snake, qemu):
    # No key is repeated on restore. The direction or earlier score must
    # already be present before the first new input.
    _press(debug, 'n' if snake else 's', qemu=qemu)
    result = _state(debug, snake, qemu)
    state = result['state']
    if snake:
        assert state['cells'] == [282, 312, 311, 310] and state['tick_count'] == 5
        assert state['direction'] == 0 and state['turn_queued'] == 0 and state['score'] == 1
        assert state['rng_seed'] == 10589 and state['food_cell'] == 389
    else:
        assert state == dict(seed=51464, total=37, scores=[25, 12, 0], turn=2, rolls=1, holds=0,
                             dice=[1, 4, 1, 4, 3])
    point = debug.breakpoint(_base(debug, qemu=qemu) + (0xcd if snake else 0x13b))
    _press(debug, 'escape' if snake else 's', qemu=qemu, terminal=True)
    if snake:
        assert _physical(debug, 0x449, 1, qemu=qemu) == b'\x03'
    else:
        assert _dice_state(debug, qemu=qemu) == dict(state, turn=3)
    assert _exit(debug, point, qemu=qemu)['exit_code'] == 0
    return result


@pytest.mark.parametrize('snake', [False, True], ids=['five-dice', 'snake'])
def test_original_game_reopens_each_own_state_and_refuses_the_other(tmp_path, snake, record_property):
    runtime = _runtime()
    boot = digest(runtime['boot_image'])
    game = SNAKE if snake else DICE
    pin = SNAKE_SHA if snake else DICE_SHA
    assert digest(game) == pin
    root = tmp_path / 'play'
    directory = root / 'GAMES' / ('SNAKE' if snake else 'DICE')
    directory.mkdir(parents=True)
    source = directory / game.name
    source.write_bytes(game.read_bytes())
    original = _tree(root)
    database = tmp_path / 'application.fdb'
    with Project.create(database, source, image='mz' if snake else 'com') as project:
        project.analyze(max_instructions=6000)
    if not snake:
        baseline = prepare_dos_baseline(runtime['boot_image'], tmp_path / 'boot.img', runtime['mcopy'],
                                        config=b'SWITCHES=/F\r\n' + BASELINE_CONFIG)

    def launch(project, qemu):
        if not qemu:
            return project.debugger(str(runtime['dosbox']), directory, backend='dosbox')
        if snake:
            return _launch(project, directory, runtime, qemu=True, workspace_root=root)
        return _open(project, runtime, directory, baseline['image'], 'qemu-dos')

    checkpoints = {}
    display = {}
    runs = set()
    saved = []
    future = []
    for qemu in (False, True):
        with Project(database) as project, launch(project, qemu) as debug:
            runs.add(debug.run_id)
            process = debug.vm.process if qemu else debug.rpc.process
            saved.append(_play_to_save(debug, snake, qemu))
            if snake:
                display[qemu] = _rendered(project, debug, tmp_path, 'native' if qemu else 'reference')
            state = debug.save_state(name='qemu.qcow2' if qemu else 'dosbox.sav')
            native_format = 'fdisbull-qemu-dos-workspace-qcow2-v1' if snake else 'fdisbull-qemu-dos-process-qcow2-v2'
            assert state['metadata']['format'] == (native_format if qemu else 'dosbox-x-native')
            checkpoints[qemu] = state
            future.append(_finish_game(debug, snake, qemu))
        assert process.poll() == 0
    for pair in (saved, future):
        assert pair[0]['state'] == pair[1]['state'] and pair[0]['game_sha256'] == pair[1]['game_sha256']
    for qemu in (False, True):
        with Project(database) as project, launch(project, qemu) as debug:
            runs.add(debug.run_id)
            process = debug.vm.process if qemu else debug.rpc.process
            _wrong_format(project, debug, process, checkpoints[not qemu]['artifact'],
                          'DOSBox native state' if qemu else 'QEMU native state')
            if snake and not qemu:
                # DOSBox-X needs the receiving game to establish its VGA
                # mapping first. This is a new session with no game inputs.
                _advance(debug, qemu=False, milliseconds=300)
                assert _physical(debug, 0x449, 1, qemu=False) == b'\x13'
                assert _snake_state(debug, qemu=False)['tick_count'] == 0
            own = checkpoints[qemu]
            loaded = debug.load_state(own['artifact'])
            if qemu:
                assert loaded['source_binding_restored'] and process.poll() == 0
                process = debug.vm.process
            else:
                assert loaded['sha256'] == own['sha256']
            _idle_keyboard(debug, 'qemu-dos' if qemu else 'dosbox')
            assert _state(debug, snake, qemu) == saved[int(qemu)]
            if snake:
                # Verify VGA RAM immediately. The displayed image has its
                # own publication boundary after restoring DOSBox-X.
                if not qemu:
                    _advance(debug, qemu=False, milliseconds=40)
                label = 'native-restored' if qemu else 'reference-restored'
                assert _rendered(project, debug, tmp_path, label) == display[qemu]
                assert _state(debug, snake, qemu) == saved[int(qemu)]
            assert _finish_game(debug, snake, qemu) == future[int(qemu)]
        assert process.poll() == 0
    with Project(database) as project:
        records = project.debug_runs()['runs']
        assert {r['id'] for r in records} == runs and len(records) == len(runs) == 4
        assert all(r['ended'] and r['metadata']['source_sha256'] == pin for r in records)
        for qemu, state in checkpoints.items():
            assert project.debug_state_info(state['artifact'])['sha256'] == state['sha256']
            record_property('qemu_state_sha256' if qemu else 'dosbox_state_sha256', state['sha256'])
    assert digest(game) == digest(source) == pin and _tree(root) == original
    assert digest(runtime['boot_image']) == boot
    if not snake:
        assert digest(baseline['image']) == baseline['prepared_sha256']
    record_property('source_sha256', pin)
    record_property('fallback_screen_sha256', saved[0]['screen_sha256'])
    record_property('next_screen_sha256', future[0]['screen_sha256'])
    record_property('game_states_sha256', sha256(json.dumps([saved, future], sort_keys=True).encode()).hexdigest())
    record_property('checkpoint_region_sha256', saved[0]['game_sha256'])
    record_property('continued_region_sha256', future[0]['game_sha256'])
    if snake:
        record_property('dosbox_rendered_rgb_sha256', display[False][1])
        record_property('qemu_rendered_rgb_sha256', display[True][1])
        record_property('dosbox_initial_graphics_ms', 300)
        record_property('dosbox_frame_refresh_ms', 40)
    record_property('public_runs_ended', 4)
    record_property('foreign_refusals', 2)
    record_property('fallback_exit_code', 0)
