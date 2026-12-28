"""Opt-in native checks for the DOSBox-X real-mode console-wait candidate."""
import base64
import os
from pathlib import Path

import pytest

from fdisbull.project import Project
from native_fixture import _read
from test_dos_guest_exit import create_project


@pytest.fixture
def console_backend():
    if os.environ.get('FDISBULL_REQUIRE_DOSBOX_CONSOLE_WAIT') != '1':
        pytest.skip('Select the separate DOSBox-X console-wait candidate explicitly')
    if not os.environ.get('FDISBULL_DOSBOX'):
        pytest.fail('Set FDISBULL_DOSBOX to the console-wait candidate')
    return str(Path(os.environ['FDISBULL_DOSBOX']).resolve(strict=True))


def read(debug, segment, offset, count):
    result = _read(debug, segment, offset, count)
    return base64.b64decode(result['data_base64'], validate=True)


def vector(debug, number):
    raw = read(debug, 0, 4 * number, 4)
    return int.from_bytes(raw[2:], 'little'), int.from_bytes(raw[:2], 'little')


def at_idle_iret(debug, psp, service):
    regs = debug.registers()
    assert regs['cpu_mode'] == 'real'
    seg = regs['segments']
    cs, ip = int(seg['cs'], 16), int(regs['instruction_pointer'], 16)
    ss, sp = int(seg['ss'], 16), int(regs['general']['esp'], 16) & 0xffff
    idle_cs, idle_ip = vector(debug, 0x28)
    dos_cs, dos_ip = vector(debug, 0x21)
    assert (cs, ip) == (idle_cs, idle_ip + 6)
    assert read(debug, cs, ip, 1) == b'\xcf'
    # Hardware interrupt return IP, CS, FLAGS, then the thunk's saved AX
    # and the original INT 21h caller's IP and CS. Address the live IVT.
    stack = read(debug, ss, sp, 12)
    words = [int.from_bytes(stack[i:i+2], 'little') for i in range(0, 12, 2)]
    assert words[:2] == [dos_ip + 24, dos_cs]
    assert read(debug, dos_cs, words[0], 3) == bytes.fromhex('58 eb e6')
    assert words[3:] == [(service << 8) | 0x5a, 0x105, psp]
    assert read(debug, 0, 0x449, 3) == b'\x03\x50\x00'
    return (cs, ip, ss, sp, stack)


def run(debug):
    return debug.run(timeout_ms=5000, guest_ms=750, fast_forward=True)


def exited(result, code, psp):
    assert result['outcome'] == 'guest_exit', result
    guest = result['session']['stop_reason']['guest_exit']
    assert int(guest['psp'], 16) == psp and not guest['resident']
    assert guest['requested_exit_code'] == code


@pytest.mark.parametrize('service', [7, 8])
def test_saved_idle_return_lives_on_guest_stack(tmp_path, console_backend, service):
    # mov ax,service:5A / int 21h / mov ah,4Ch / int 21h
    source = bytes([0xb8, 0x5a, service]) + bytes.fromhex('cd21 b44c cd21')
    path = create_project(tmp_path, source)
    with Project(path) as project:
        with project.debugger(console_backend, tmp_path, backend='dosbox') as debug:
            first = debug.rpc.process
            psp = int(debug.registers()['segments']['ds'], 16)
            assert run(debug)['outcome'] == 'guest_time'
            saved = at_idle_iret(debug, psp, service)
            artifact = debug.save_state()['artifact']
            debug.load_state(artifact)
            assert at_idle_iret(debug, psp, service) == saved
            debug.keyboard_press('k', hold_ms=80, gap_ms=80)
            exited(run(debug), ord('k'), psp)
    assert first.poll() == 0
    with Project(path) as project:
        with project.debugger(console_backend, tmp_path, backend='dosbox') as other:
            second = other.rpc.process
            other.load_state(artifact)
            assert at_idle_iret(other, psp, service) == saved
            # The old return into a host STOP thunk diverges even without a key.
            assert run(other)['outcome'] == 'guest_time'
            at_idle_iret(other, psp, service)
            other.keyboard_press('m', hold_ms=80, gap_ms=80)
            exited(run(other), ord('m'), psp)
    assert second.poll() == 0


def test_redirected_stdin_does_not_wait_for_a_keyboard(tmp_path, console_backend):
    (tmp_path/'INPUT.TXT').write_bytes(b'Z')
    # Open the file, force-duplicate it to STDIN, read character and exit with AL.
    code = bytes.fromhex('ba2001 b8003d cd21 89c3 31c9 b446 cd21 b408 cd21 b44c cd21')
    path = create_project(tmp_path, code.ljust(32, b'\0') + b'INPUT.TXT\0')
    with Project(path) as project:
        with project.debugger(console_backend, tmp_path, backend='dosbox') as debug:
            psp = int(debug.registers()['segments']['ds'], 16)
            exited(run(debug), ord('Z'), psp)


def test_buffered_extended_key_does_not_idle_on_its_second_byte(tmp_path, console_backend):
    # Both reads must finish on one physical Up key. The second returns its scan code.
    path = create_project(tmp_path, bytes.fromhex('b407 cd21 b407 cd21 b44c cd21'))
    with Project(path) as project:
        with project.debugger(console_backend, tmp_path, backend='dosbox') as debug:
            psp = int(debug.registers()['segments']['ds'], 16)
            assert run(debug)['outcome'] == 'guest_time'
            debug.keyboard_press('up', hold_ms=50, gap_ms=100)
            exited(run(debug), 0x48, psp)


def test_guest_idle_vector_stays_on_original_con_path(tmp_path, console_backend):
    # Install our own idle ISR at 0120h: increment a word, STI / HLT / IRET.
    code = bytes.fromhex('ba2001 b82825 cd21 b408 cd21 b44c cd21')
    handler = bytes.fromhex('2e ff06 4001 fb f4 cf')
    path = create_project(tmp_path, (code.ljust(32, b'\0') + handler).ljust(66, b'\0'))
    with Project(path) as project:
        with project.debugger(console_backend, tmp_path, backend='dosbox') as debug:
            psp = int(debug.registers()['segments']['ds'], 16)
            assert run(debug)['outcome'] == 'guest_time'
            assert vector(debug, 0x28) == (psp, 0x120)
            assert int.from_bytes(read(debug, psp, 0x140, 2), 'little') > 0
            regs = debug.registers()
            assert int(regs['segments']['cs'], 16) == psp
            ss, sp = int(regs['segments']['ss'], 16), int(regs['general']['esp'], 16) & 0xffff
            stack = read(debug, ss, sp, 4)
            ip, cs = int.from_bytes(stack[:2], 'little'), int.from_bytes(stack[2:], 'little')
            # The built-in synthetic interrupt wrapper still owns this return.
            assert read(debug, cs, ip - 2, 4) == bytes.fromhex('cd28 fe38')
            debug.keyboard_press('x', hold_ms=80, gap_ms=80)
            exited(run(debug), ord('x'), psp)
