"""Explicit fallback to a separately prepared DOSBox state in one original game."""
import hashlib

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import BASELINE_CONFIG, digest, prepare_dos_baseline
from test_dos_fallback_rehearsal_native import _idle_keyboard, _open, _runtime
from test_qemu_dos_game_parity_native import (
    _ATTT, _ATTT_SHA256, _play_one_move, _round_state, _text_screen,
)


def _observe(debug, directory, label, qemu):
    state = _round_state(debug, qemu=qemu)
    text = _text_screen(debug, qemu=qemu, diagnostic_dir=directory, label=label)
    return state, hashlib.sha256(text.encode()).hexdigest()


def _midpoint(debug, directory, qemu):
    if qemu:
        assert debug.clock_advance(750_000_000, timeout_ms=5000)['clock_budget']['deadline_reached']
    else:
        assert debug.run(timeout_ms=5000, guest_ms=750, fast_forward=True)['outcome'] == 'guest_time'
    assert _round_state(debug, qemu=qemu)['board'] == ' ' * 9
    for key in ('q', '4', 'w', '5'):
        _play_one_move(debug, key, qemu=qemu)
    _idle_keyboard(debug, 'qemu-dos' if qemu else 'dosbox')
    result = _observe(debug, directory, 'four-moves', qemu)
    assert result[0] == dict(board='xx oo    ', player=1, winner=0, starts=1, wins=[0, 0], turns=4)
    return result


def _wrong_format(project, debug, owner, artifact, message):
    count = project.db.execute('SELECT count(*) FROM debug_runs').fetchone()[0]
    registers = debug.registers()
    with pytest.raises(ValueError, match=message):
        debug.load_state(artifact)
    assert owner.poll() is None
    assert debug.registers() == registers
    assert project.db.execute('SELECT count(*) FROM debug_runs').fetchone()[0] == count


def test_original_game_fallback_requires_its_own_checkpoint(tmp_path, record_property):
    runtime = _runtime()
    boot_sha = digest(runtime['boot_image'])
    baseline = prepare_dos_baseline(runtime['boot_image'], tmp_path / 'boot.img', runtime['mcopy'],
                                    config=b'SWITCHES=/F\r\n' + BASELINE_CONFIG)
    directory = tmp_path / 'game'
    directory.mkdir()
    source = directory / 'ATTT.COM'
    source.write_bytes(_ATTT.read_bytes())
    assert digest(source) == _ATTT_SHA256
    database = tmp_path / 'original.fdb'
    run_ids = []
    with Project.create(database, source, image='com') as project:
        project.analyze(max_instructions=4096)
        with project.debugger(str(runtime['dosbox']), directory, backend='dosbox') as legacy:
            owner = legacy.rpc.process
            run_ids.append(legacy.run_id)
            midpoint = _midpoint(legacy, tmp_path, False)
            fallback = legacy.save_state('fallback.sav')
            assert fallback['metadata']['format'] == 'dosbox-x-native'
        assert owner.poll() == 0

    with Project(database) as project:
        with _open(project, runtime, directory, baseline['image'], 'qemu-dos') as native:
            run_ids.append(native.run_id)
            owner = native.vm.process
            assert _midpoint(native, tmp_path, True) == midpoint
            checkpoint = native.save_state(name='native.qcow2')
            assert checkpoint['metadata']['format'] == 'fdisbull-qemu-dos-process-qcow2-v2'
            _wrong_format(project, native, owner, fallback['artifact'], 'DOSBox native state')
            assert native.vm.process is owner and _observe(native, tmp_path, 'refused', True) == midpoint
            _play_one_move(native, 'e', qemu=True)
            win = _observe(native, tmp_path, 'qemu-win', True)
            assert win[0] == dict(board='xxxoo    ', player=1, winner=1, starts=1, wins=[1, 0], turns=5)
        assert owner.poll() == 0

    with Project(database) as project:
        # No run can appear between closing QEMU and explicitly opening DOSBox.
        assert {r['id'] for r in project.debug_runs()['runs']} == set(run_ids)
        with project.debugger(str(runtime['dosbox']), directory, backend='dosbox') as legacy:
            owner = legacy.rpc.process
            run_ids.append(legacy.run_id)
            _wrong_format(project, legacy, owner, checkpoint['artifact'], 'QEMU native state')
            assert legacy.rpc.process is owner
            assert legacy.load_state(fallback['artifact'])['sha256'] == fallback['sha256']
            _idle_keyboard(legacy, 'dosbox')
            assert _observe(legacy, tmp_path, 'rollback', False) == midpoint
            _play_one_move(legacy, 'e', qemu=False)
            assert _observe(legacy, tmp_path, 'legacy-win', False) == win
            _play_one_move(legacy, 'space', qemu=False)
            assert _round_state(legacy, qemu=False) == dict(
                board=' ' * 9, player=2, winner=0, starts=2, wins=[1, 0], turns=0)
            legacy.keyboard_press('escape', hold_ms=80, gap_ms=80)
            result = legacy.run(timeout_ms=5000, guest_ms=750, fast_forward=True)
            assert result['outcome'] == 'guest_exit'
            assert result['session']['stop_reason']['guest_exit']['requested_exit_code'] == 0
        assert owner.poll() == 0
    with Project(database) as project:
        runs = project.debug_runs()['runs']
        assert len(runs) == len(set(run_ids)) == 3 and all(r['ended'] is not None for r in runs)
        assert {r['id'] for r in runs} == set(run_ids)
        for saved in (fallback, checkpoint):
            assert project.debug_state_info(saved['artifact'])['sha256'] == saved['sha256']
    assert digest(runtime['boot_image']) == boot_sha and digest(baseline['image']) == baseline['prepared_sha256']
    assert digest(_ATTT) == digest(source) == _ATTT_SHA256
    record_property('source_sha256', _ATTT_SHA256)
    record_property('fallback_screen_sha256', midpoint[1])
    record_property('winning_screen_sha256', win[1])
    record_property('fallback_exit_code', 0)
