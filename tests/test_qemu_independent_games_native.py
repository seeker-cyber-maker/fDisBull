"""Independent original-game outcomes on real QEMU without a reference runtime."""
import hashlib
import json

import pytest

from test_qemu_dos_game_parity_native import _fresh_complete_round, qemu_game_runtime
from test_qemu_dos_workloads_native import _five_dice, _snake, _workload_inputs, DICE_SHA, SNAKE_SHA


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
