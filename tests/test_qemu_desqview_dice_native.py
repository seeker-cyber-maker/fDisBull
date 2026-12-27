"""Checkpoint a physical DOS key after consumption and before scoring in DESQview."""
import json
import os
from pathlib import Path
import struct
import sys

from fdisbull.project import Project
from support.desqview_guest import keys, observe, observe_program, program, read, run, screen, seek
from support.dos_guest_receiver import receive
from support.dos_process_fixture import digest
from test_qemu_desqview_game_native import _await_text, _command, _disk, _keyboard_return, _machine
from test_qemu_desqview_native import assert_recovered, desqview_disk, reject_prior_evidence, retired
from test_qemu_dos_workloads_native import DICE, DICE_SHA


# Candidate only for the pinned BudgetDOS layout. Source, current task,
# process membership and physical bytes must independently match on every stop.
_BASE = 0x20920
_READ_RETURN = 0xC6
_CODE_BYTES = 504
_TAIL = 0x2C9
# seed, total, SUM, PAIR, FIVE, turn, rolls, holds and five dice. These are
# the unmodified fixture's expected states immediately BEFORE each score.
_BEFORE = (
    (57466, 0, 0, 0, 0, 0, 3, 1, 3, 6, 5, 6, 5),
    (58439, 25, 25, 0, 0, 1, 1, 0, 6, 1, 4, 1, 6),
    (51464, 37, 25, 12, 0, 2, 1, 0, 1, 4, 1, 4, 3),
)


def _frame(rows):
    """Only accept the last complete, unsubmitted command prompt on screen."""
    lines = [row.strip() for row in rows if row.strip()]
    if len(lines) < 6 or lines[-1] != '1-5 toggle hold, R reroll, S score:':
        return None
    return lines[-6:-1]


def _expected(state):
    _, total, *card = state[:5]
    turn, roll, holds, *dice = state[5:]
    category = ('SUM', 'PAIR', 'FIVE')[turn]
    return [f'FIVE DICE - turn {turn+1} category {category} roll {roll}',
            'Dice:  ' + ' '.join(map(str, dice)),
            'Hold:  ' + ' '.join(str(holds >> i & 1) for i in range(5)),
            f'Total: {total}',
            'Scorecard SUM/PAIR/FIVE (0 until scored): ' + '/'.join(map(str, card))]


def _scoreboard(debug, turn):
    expected = _expected(_BEFORE[turn])
    rows = _await_text(debug, f'Five Dice turn {turn+1}', lambda rows: _frame(rows) == expected)
    return _frame(rows)


def _completed(rows):
    lines = [row.strip() for row in rows if row.strip()]
    return lines[-3:] == ['Turn score: 0', 'Game over! Total: 37', 'C:\\>']


def test_only_the_current_dice_prompt_and_completed_turn_count():
    earlier, later = (_expected(state) for state in _BEFORE[:2])
    prompt = '1-5 toggle hold, R reroll, S score:'
    history = [*earlier, prompt + ' s', *later, prompt, ' ']
    assert _frame(history) == later
    assert _frame(history + ['s']) is None
    assert _frame([*earlier, prompt, *later[:2]]) is None
    completed = [*history, 'Turn score: 0', 'Game over! Total: 37', 'C:\\>']
    assert _completed(completed)
    assert not _completed(completed[:-1]) and not _completed(completed + ['another command'])


def _score_input(project, debug, turn):
    data = DICE.read_bytes()
    assert digest(DICE) == DICE_SHA and len(data) == _TAIL + 18
    assert data[_READ_RETURN-4:_READ_RETURN] == bytes.fromhex('b401cd21')
    view = observe_program(project, debug, data, _BASE, path=r'\DICE.COM', pin=DICE_SHA,
                           stop_offset=_READ_RETURN, ranges=1, verified_bytes=_CODE_BYTES)
    binding, = view['bindings']
    assert binding['linear_start'] == _BASE and binding['length'] == _CODE_BYTES
    assert int(debug.registers()['registers']['rax'], 0) & 255 == ord('s')
    state = debug.input_state()
    assert state['valid'] and not state['pending_edges'] and not state['leases']
    # The mutable tail is data, never part of a source binding. Confirm it
    # independently on the same translated 4 KiB page as the verified code.
    physical = binding['physical_start']
    assert physical % 4096 == _BASE % 4096 and physical % 4096 + len(data) <= 4096
    tail = view['window'][_TAIL:]
    assert read(debug, physical + _TAIL, len(tail), 'physical') == tail
    assert struct.unpack('<5H8B', tail) == _BEFORE[turn]
    return view


def _isolated(dice, monitor):
    assert dice['epoch'] == monitor['epoch']
    assert all(dice[k] != monitor[k] for k in ('task', 'process', 'episode', 'handle'))


def _continue(project, debug, control):
    before = debug.vm.process
    loaded = debug.load_state(control['artifact'])
    assert before.poll() is not None
    assert loaded['sha256'] == control['checkpoint'] and loaded['checkpoint_epoch'] == 1
    assert not loaded['source_binding_restored']
    assert loaded['registers'] == control['cpu'] == debug.registers()
    dice = _score_input(project, debug, 0)
    prior = control['dice']
    assert_recovered(project, dict(prior, window=bytes.fromhex(prior['window'])), dice)
    assert dice['process'] == prior['process']
    # DOS already delivered S. The program must score once without another key.
    middle = _scoreboard(debug, 1)
    keys(debug, 'alt', 'z')
    screen(debug, 'BudgetDOS')
    keys(debug, 'alt', 's')
    screen(debug, 'Switch Windows', 'Native Target')
    keys(debug, '1')
    screen(debug, 'Native═Target', 'Expanded Memory')
    old = control['monitor']
    member = program(control['image'])
    monitor = observe(project, debug, member, seek(debug, member, expected_base=old['base']))
    _isolated(dice, monitor)
    assert all(monitor[k] == old[k] for k in ('process', 'handle'))
    assert all(monitor[k] != old[k] for k in ('task', 'episode', 'epoch'))
    assert not monitor['created'] and not monitor['process_created']
    reject_prior_evidence(project, old, monitor)
    keys(debug, 'alt', 's', '2')
    screen(debug, 'BudgetDOS')
    keys(debug, 'alt', 'z')
    assert _scoreboard(debug, 1) == middle
    for turn in (1, 2):
        _keyboard_return(debug, 's', _BASE + _READ_RETURN)
        active = _score_input(project, debug, turn)
        assert all(active[k] == dice[k] for k in ('task', 'handle', 'epoch', 'process', 'episode'))
        if turn == 1:
            final = _scoreboard(debug, 2)
    _await_text(debug, 'final score and shell return', _completed)
    return dict(run=debug.run_id, epoch=dice['epoch'], monitor=monitor['task'], dice=dice['task'],
                observed=dict(after_resume=middle, after_pair=final, final_score=37, returned_to_shell=True))


def _receiver(control):
    image = Path(control['image'])
    assert digest(image) == control['pin']
    with Project(control['database']) as project, \
            _machine(project, image, control['pin'], program=DICE, application_pin=DICE_SHA) as debug:
        assert debug.run_id != control['run']
        result = _continue(project, debug, control)
        owner = debug.vm.process
    assert owner.poll() is not None
    return dict(result, pid=os.getpid())


def test_desqview_dice_restores_consumed_key_before_score(tmp_path, desqview_disk, record_property):
    image = _disk(tmp_path, desqview_disk, program=DICE, pin=DICE_SHA)
    pin = digest(image)
    member = program(image)
    database = tmp_path / 'dice.fdb'
    with Project.create(database, image, arch='x86', bits=32, base=0, entry=0) as project, \
            _machine(project, image, pin, program=DICE, application_pin=DICE_SHA) as debug:
        run(debug, 5200)
        screen(debug, 'Open Window', 'Quit DESQview')
        keys(debug, 'enter')
        screen(debug, 'Native Target', 'Native Anchor')
        keys(debug, 'n', 't')
        screen(debug, 'Native═Target', 'Expanded Memory')
        monitor = observe(project, debug, member, seek(debug, member))
        keys(debug, 'alt', 'o', 'n', 'd')
        run(debug, 1600)
        screen(debug, 'BudgetDOS', r'C:\COMMAND.COM /E:2048')
        _command(debug, 'dice')
        keys(debug, 'alt', 'z')
        screen(debug, 'FIVE DICE - turn 1 category SUM roll 1')
        keys(debug, '1', 'r', 'r')
        initial = _scoreboard(debug, 0)
        _keyboard_return(debug, 's', _BASE + _READ_RETURN)
        dice = _score_input(project, debug, 0)
        _isolated(dice, monitor)
        cpu = debug.registers()
        saved = debug.save_state(name='delivered-score.qcow2')
        assert not saved['metadata']['runtime_tracking_controls_serialized']
        control = dict(run=debug.run_id, image=str(image), database=str(database), pin=pin, cpu=cpu,
                       artifact=saved['artifact'], checkpoint=saved['sha256'],
                       monitor={k: v for k, v in monitor.items() if k != 'window'},
                       dice=dict(dice, window=dice['window'].hex()))
        hot = _continue(project, debug, control)
        owner = debug.vm.process
    assert owner.poll() is not None and digest(image) == pin
    cold = receive(__file__, control)
    assert cold['run'] != hot['run'] == control['run']
    assert len({dice['epoch'], hot['epoch'], cold['epoch']}) == 3
    assert hot['observed'] == cold['observed']
    assert digest(image) == pin and digest(DICE) == DICE_SHA
    with Project(database) as project:
        tasks = {monitor['task'], dice['task'], hot['monitor'], hot['dice'], cold['monitor'], cold['dice']}
        assert len(tasks) == 6
        for task in tasks:
            retired(project, task)
        runs = project.debug_runs()['runs']
        assert len(runs) == 2 and all(row['ended'] is not None for row in runs)
    record_property('application_sha256', DICE_SHA)
    record_property('prepared_sha256', pin)
    record_property('checkpoint_sha256', saved['sha256'])
    record_property('checkpoint_input', 'S in AL after DOS keyboard return, before SUM scoring')
    record_property('game_verified_code_bytes', _CODE_BYTES)
    record_property('game_physical_data_bytes', 18)
    record_property('distinct_retired_tasks', len(tasks))
    record_property('continuations', json.dumps(dict(before=initial, hot=hot['observed'],
                    cold=cold['observed']), sort_keys=True))


if __name__ == '__main__':
    print(json.dumps(_receiver(json.load(sys.stdin))))
