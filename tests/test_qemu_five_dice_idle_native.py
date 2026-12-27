"""FreeDOS 1.4 console wait in the original Five Dice COM, with a fresh QEMU owner."""
from hashlib import sha256
import json
import os
from pathlib import Path
import struct

import pytest

from fdisbull.freedos_runtime import LOCK
from fdisbull.project import Project
from support.dos_process_fixture import BASELINE_CONFIG, digest, prepare_dos_baseline
from test_dos_fallback_rehearsal_native import _idle_keyboard, _open
from test_dos_workload_fallback_native import _finish_game, _play_to_save, _state
from test_qemu_dos_process_native import live_word, number
from test_qemu_dos_workloads_native import DICE, DICE_SHA, _physical, _tree, _workload_inputs
from test_qemu_independent_games_native import _check_cold_binding


READ_IP = 0x1C2
READ = bytes.fromhex('b401cd21')


def _read(debug, address, size):
    data = _physical(debug, address, size, qemu=True)
    assert len(data) == size
    return data


def _vector(debug):
    ip, cs = struct.unpack('<HH', _read(debug, 0x28 * 4, 4))
    assert (cs, ip) != (0, 0)
    assert _read(debug, cs * 16 + ip, 1) == b'\xcf'
    return cs, ip


def _call_site(debug):
    info = debug.dos_process_info()
    psp = number(info['psp_segment'])
    registers = debug.registers()
    assert info['state'] == 'active' and registers['cpu_mode'] == 'real'
    assert number(info['source_mapping']['runtime_base']) == psp * 16 + 0x100
    assert live_word(registers, 'cs') == psp and number(registers['instruction_pointer']) == READ_IP
    assert _read(debug, psp * 16 + READ_IP, len(READ)) == READ
    return psp, live_word(registers, 'ss'), live_word(registers, 'rsp', 'esp', 'sp')


def _idle_observation(debug, caller, vector):
    """Prove both interrupt frames. INT 28h and INT 2Ah can share an IRET."""
    psp, caller_ss, caller_sp = caller
    assert _vector(debug) == vector
    registers = debug.registers()
    assert registers['cpu_mode'] == 'real'
    assert (live_word(registers, 'cs'), number(registers['instruction_pointer'])) == vector
    assert number(registers['linear_pc']) == vector[0] * 16 + vector[1]
    ss = live_word(registers, 'ss')
    sp = live_word(registers, 'rsp', 'esp', 'sp')
    # kernel/dosidle.asm, Do_DosI pushes AX, ES, MachineId, the two user_r
    # words, then PSP:30h and PSP:2eh before INT 28h pushes FLAGS, CS and IP.
    nested = _read(debug, ss * 16 + sp, 20)
    ip, cs, _, user_sp, user_ss, frame_ss, frame_sp, _, _, _ = struct.unpack('<10H', nested)
    assert ip >= 2 and _read(debug, cs * 16 + ip - 2, 2) == b'\xcd\x28'
    assert (user_sp, user_ss) == struct.unpack('<HH', _read(debug, psp * 16 + 0x2E, 4))
    assert (user_ss, user_sp) == (frame_ss, frame_sp) == (caller_ss, (caller_sp - 24) & 0xffff)
    # hdr/stacks.inc, PUSH$ALL and the CPU's INT 21h frame form a 24-byte iregs.
    user = _read(debug, user_ss * 16 + user_sp, 24)
    assert user[1] == 0x01
    assert struct.unpack_from('<HH', user, 18) == (READ_IP + len(READ), psp)
    assert _read(debug, psp * 16 + READ_IP, len(READ)) == READ
    return dict(vector=f'{vector[0]:04x}:{vector[1]:04x}', idle_return=f'{cs:04x}:{ip:04x}',
                read_return=f'{psp:04x}:{READ_IP + len(READ):04x}', idle_stack=f'{ss:04x}:{sp:04x}',
                interrupt_frames_sha256=sha256(nested + user).hexdigest())


def _check_wait(debug, caller, vector, saved):
    _idle_keyboard(debug, 'qemu-dos')
    assert debug.keyboard_state()['keyboard']['frame_keys'] == []
    observed = _idle_observation(debug, caller, vector)
    assert _state(debug, False, qemu=True) == saved
    return observed


def _finish(debug):
    # Reuse the paired oracle. Two downstream physical S presses must score
    # the second category, finish the third turn, and actually return to DOS.
    result = _finish_game(debug, False, qemu=True)
    process = debug.dos_process_info()
    assert process['state'] == 'exited'
    assert process['termination']['type'] == 'normal' and process['termination']['code'] == 0
    return result


def test_original_five_dice_int28_cold_continuation(tmp_path, pytestconfig, record_property):
    if not pytestconfig.getoption('--require-qemu-games', default=False):
        pytest.skip('Select independent original-game acceptance with --require-qemu-games')
    assert pytestconfig.pluginmanager.hasplugin('qemu-games')
    runtime = _workload_inputs(paired=False)
    assert 'dosbox' not in runtime and runtime['boot_sha256'] == LOCK['boot']
    runtime['qemu_img'] = Path(os.environ['FDISBULL_QEMU_IMG']).expanduser().resolve(strict=True)
    assert runtime['qemu_img'].is_file() and os.access(runtime['qemu_img'], os.X_OK)
    assert digest(DICE) == DICE_SHA
    root = tmp_path / 'play'
    directory = root / 'GAMES' / 'DICE'
    directory.mkdir(parents=True)
    source = directory / DICE.name
    source.write_bytes(DICE.read_bytes())
    before = _tree(root)
    baseline = prepare_dos_baseline(runtime['boot_image'], tmp_path / 'boot.img', runtime['mcopy'],
                                    config=b'SWITCHES=/F\r\n' + BASELINE_CONFIG)
    database = tmp_path / 'idle.fdb'

    def launch(project):
        return _open(project, runtime, directory, baseline['image'], 'qemu-dos')

    with Project.create(database, source, image='com') as project:
        project.analyze(max_instructions=6000)
        with launch(project) as debug:
            origin, first = debug.vm.process, debug.run_id
            saved = _play_to_save(debug, False, qemu=True)
            caller = _call_site(debug)
            vector = _vector(debug)
            point = debug.breakpoint(vector[0] * 16 + vector[1])
            assert point['guest_code_modified'] is False
            stopped = debug.clock_advance(750_000_000, timeout_ms=10000)
            assert stopped['outcome'] == 'breakpoint'
            assert point['breakpoint_id'] in stopped['session']['stop_reason']['breakpoint_ids']
            assert debug.delete_breakpoint(point['breakpoint_id'])['deleted'] is True
            idle = _check_wait(debug, caller, vector, saved)
            for name, value in idle.items():
                record_property(name, value)
            checkpoint = debug.save_state(name='int28.qcow2')
            assert checkpoint['metadata']['format'] == 'fdisbull-qemu-dos-process-qcow2-v2'
            future = _finish(debug)
    assert origin.poll() == 0 and _tree(root) == before

    with Project(database) as project, launch(project) as debug:
        receiver, second = debug.vm.process, debug.run_id
        assert first != second
        loaded = debug.load_state(checkpoint['artifact'])
        restored = debug.vm.process
        assert receiver.poll() == 0 and restored is not receiver and restored.poll() is None
        _check_cold_binding(loaded, checkpoint, first, snake=False)
        # Verify the suspended kernel call before any key or guest-time advance.
        assert _check_wait(debug, caller, vector, saved) == idle
        assert _finish(debug) == future
    assert restored.poll() == 0
    with Project(database) as project:
        runs = project.debug_runs()['runs']
        assert len(runs) == 2 and {row['id'] for row in runs} == {first, second}
        assert all(row['ended'] and row['state'] == 'exited' and row['metadata']['source_sha256'] == DICE_SHA
                   and row['metadata']['backend'] == 'qemu-dos' for row in runs)
        assert project.debug_state_info(checkpoint['artifact'])['sha256'] == checkpoint['sha256']
    assert _tree(root) == before and digest(source) == digest(DICE) == DICE_SHA
    assert digest(runtime['boot_image']) == runtime['boot_sha256']
    assert digest(baseline['image']) == baseline['prepared_sha256']
    record_property('source_sha256', DICE_SHA)
    record_property('boot_sha256', runtime['boot_sha256'])
    record_property('qemu_state_sha256', checkpoint['sha256'])
    record_property('checkpoint_screen_sha256', saved['screen_sha256'])
    record_property('continued_screen_sha256', future['screen_sha256'])
    record_property('score_after_restore', future['state']['total'])
    record_property('scorecard_after_restore', json.dumps(future['state']['scores']))
    record_property('public_runs_ended', len(runs))
    record_property('game_exit_code', 0)
