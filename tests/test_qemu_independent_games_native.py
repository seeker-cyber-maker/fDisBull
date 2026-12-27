"""Independent original-game outcomes on real QEMU without a reference runtime."""
import hashlib
import json
import os
from pathlib import Path

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import BASELINE_CONFIG, digest, prepare_dos_baseline
from test_dos_fallback_rehearsal_native import _idle_keyboard, _open
from test_dos_workload_fallback_native import _finish_game, _play_to_save, _rendered, _state
from test_qemu_dos_game_parity_native import _fresh_complete_round, qemu_game_runtime
from test_qemu_dos_workloads_native import (
    DICE, DICE_SHA, SNAKE, SNAKE_SHA, _five_dice, _launch, _snake, _snake_arrows, _tree, _workload_inputs,
)


def _evidence(record_property, source, states, exit_code):
    record_property('source_sha256', source)
    record_property('game_state_count', len(states))
    encoded = json.dumps(states, sort_keys=True, separators=(',', ':')).encode()
    record_property('game_states_sha256', hashlib.sha256(encoded).hexdigest())
    record_property('game_exit_code', exit_code)


def test_original_tic_tac_toe_independent_fresh_round(tmp_path, qemu_game_runtime, record_property):
    assert 'dosbox' not in qemu_game_runtime
    result = _fresh_complete_round(tmp_path / 'attt', qemu_game_runtime, qemu=True)
    assert result['backend'] == 'qemu-dos' and result['run_count'] == 1
    assert result['terminal'] == dict(outcome='guest_exit', code=0)
    assert not result['checkpoint_restore_performed']
    _evidence(record_property, result['source_sha256'], result['observations'], result['terminal']['code'])


@pytest.mark.parametrize('game', ['five-dice', 'snake'])
def test_original_independent_game_outcomes(tmp_path, game, record_property):
    runtime = _workload_inputs(paired=False)
    assert 'dosbox' not in runtime
    if game == 'five-dice':
        states = _five_dice(tmp_path, runtime, ('qemu-dos',))['qemu-dos']
        assert states[-1]['scores'] == [25, 12, 0] and states[-1]['total'] == 37
        assert states[-1]['turn'] == 3 and states[-1]['seed'] == 51464
        source = DICE_SHA
    else:
        states = _snake(tmp_path, runtime, ('qemu-dos',))['qemu-dos']
        assert states[4]['snake_length'] == 4 and states[4]['score'] == 1
        assert states[6]['cells'] == [282, 312, 311, 310] and states[-1] == states[0]
        source = SNAKE_SHA
    result = json.loads((tmp_path / 'qemu-dos-output/observations.json').read_text())
    assert result['backend'] == 'qemu-dos' and result['source_sha256'] == source
    assert result['completion']['exit_code'] == 0 and result['completion']['outcome'] == 'guest_exit'
    _evidence(record_property, source, states, result['completion']['exit_code'])


def test_original_snake_reopen_before_arrow_poll(tmp_path, record_property):
    runtime = _workload_inputs(paired=False)
    assert 'dosbox' not in runtime
    states = _snake_arrows(tmp_path / 'snake', runtime, qemu=True, reopen=True)
    assert [state['cells'][0] for state in states] == [278, 277, 307, 308]
    _evidence(record_property, SNAKE_SHA, states, 0)


def _check_cold_binding(loaded, checkpoint, origin_run, *, snake):
    """A cold load must adopt the saved source and only the saved guest disk."""
    assert loaded['artifact'] == checkpoint['artifact']
    assert loaded['sha256'] == checkpoint['sha256']
    assert loaded['origin_run'] == checkpoint['metadata']['origin_run'] == origin_run
    assert loaded['source_binding_restored'] is True and loaded['host_files_restored'] is False
    if snake:
        assert loaded['workspace_restored'] is True
        assert loaded['workspace'] == checkpoint['metadata']['workspace']
    else:
        assert 'workspace_restored' not in loaded and 'workspace' not in loaded


@pytest.mark.parametrize('game', ['five-dice', 'snake'])
def test_original_independent_game_cold_continuation(tmp_path, game, record_property):
    """Replay only the suffix from a new QEMU session, without preparing the receiver."""
    runtime = _workload_inputs(paired=False)
    assert 'dosbox' not in runtime
    snake = game == 'snake'
    required = ['FDISBULL_QEMU_IMG']
    if snake:
        required.append('FDISBULL_FREEDOS_RUNTIME')
    missing = [key for key in required if not os.environ.get(key)]
    if missing:
        message = 'Cold game continuation requires ' + ', '.join(missing)
        if os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1':
            pytest.fail(message)
        pytest.skip(message)
    runtime['qemu_img'] = Path(os.environ['FDISBULL_QEMU_IMG']).expanduser().resolve(strict=True)
    assert runtime['qemu_img'].is_file() and os.access(runtime['qemu_img'], os.X_OK)

    original, pin = (SNAKE, SNAKE_SHA) if snake else (DICE, DICE_SHA)
    assert digest(original) == pin
    root = tmp_path / 'play'
    directory = root / 'GAMES' / ('SNAKE' if snake else 'DICE')
    directory.mkdir(parents=True)
    source = directory / original.name
    source.write_bytes(original.read_bytes())
    before = _tree(root)
    database = tmp_path / 'game.fdb'
    if not snake:
        baseline = prepare_dos_baseline(runtime['boot_image'], tmp_path / 'boot.img', runtime['mcopy'],
                                        config=b'SWITCHES=/F\r\n' + BASELINE_CONFIG)

    def launch(project):
        if snake:
            return _launch(project, directory, runtime, qemu=True, workspace_root=root)
        return _open(project, runtime, directory, baseline['image'], 'qemu-dos')

    with Project.create(database, source, image='mz' if snake else 'com') as project:
        project.analyze(max_instructions=6000)
        with launch(project) as debug:
            origin_run = debug.run_id
            origin = debug.vm.process
            saved = _play_to_save(debug, snake, qemu=True)
            if snake:
                display = _rendered(project, debug, tmp_path, 'queued-turn')
            checkpoint = debug.save_state(name='game.qcow2')
            expected = 'fdisbull-qemu-dos-workspace-qcow2-v1' if snake else 'fdisbull-qemu-dos-process-qcow2-v2'
            assert checkpoint['metadata']['format'] == expected
            future = _finish_game(debug, snake, qemu=True)
    assert origin.poll() == 0
    assert _tree(root) == before

    # No elapsed-time warmup, input, or second copy of the prefix on this owner.
    with Project(database) as project, launch(project) as debug:
        receiver_run = debug.run_id
        assert receiver_run != origin_run
        receiver = debug.vm.process
        loaded = debug.load_state(checkpoint['artifact'])
        restored = debug.vm.process
        assert receiver.poll() == 0 and restored is not receiver and restored.poll() is None
        _check_cold_binding(loaded, checkpoint, origin_run, snake=snake)
        _idle_keyboard(debug, 'qemu-dos')
        assert _state(debug, snake, qemu=True) == saved
        if snake:
            assert _rendered(project, debug, tmp_path, 'restored-turn') == display
            assert _state(debug, snake, qemu=True) == saved
        else:
            assert int(debug.registers()['instruction_pointer'], 16) == 0x1c2
            assert debug.keyboard_state()['keyboard']['frame_keys'] == []
        assert _finish_game(debug, snake, qemu=True) == future
    assert restored.poll() == 0

    with Project(database) as project:
        runs = project.debug_runs()['runs']
        assert len(runs) == 2 and {row['id'] for row in runs} == {origin_run, receiver_run}
        assert all(row['ended'] and row['metadata']['source_sha256'] == pin
                   and row['metadata']['backend'] == 'qemu-dos' for row in runs)
        assert project.debug_state_info(checkpoint['artifact'])['sha256'] == checkpoint['sha256']
    assert _tree(root) == before and digest(source) == digest(original) == pin
    assert digest(runtime['boot_image']) == runtime['boot_sha256']
    if not snake:
        assert digest(baseline['image']) == baseline['prepared_sha256']
    else:
        record_property('restored_rgb_sha256', display[1])
    record_property('qemu_state_sha256', checkpoint['sha256'])
    record_property('checkpoint_region_sha256', saved['game_sha256'])
    record_property('continued_region_sha256', future['game_sha256'])
    record_property('public_runs_ended', len(runs))
    _evidence(record_property, pin, [saved, future], 0)
