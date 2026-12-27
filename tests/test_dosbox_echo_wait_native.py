"""Extra checks for the opt-in console wait that supports DOS AH=01h."""
import os
from pathlib import Path

import pytest

from fdisbull.project import Project
from test_dos_guest_exit import create_project
from test_dosbox_console_wait_native import at_idle_iret, exited, read, run


@pytest.fixture
def echo_backend():
    if os.environ.get("FDISBULL_REQUIRE_DOSBOX_CONSOLE_ECHO") != "1":
        pytest.skip("Select the DOSBox-X guest-stack console echo build explicitly")
    backend = Path(os.environ["FDISBULL_DOSBOX"]).resolve(strict=True)
    assert backend.is_file() and os.access(backend, os.X_OK)
    return str(backend)


def echo_once(debug, psp, key):
    # Check the real console, including the cell and cursor before the key.
    assert read(debug, 0, 0x462, 1) == b"\x00"
    x, y = read(debug, 0, 0x450, 2)
    assert x < 79 and y < 25
    before = read(debug, 0xb800, 0, 4000)[::2]
    stop = debug.breakpoint("1000:0105")
    debug.keyboard_press(key, hold_ms=80, gap_ms=80)
    result = run(debug)
    assert result["outcome"] == "breakpoint"
    assert result["session"]["stop_reason"]["breakpoint_id"] == stop["breakpoint_id"]
    debug.delete_breakpoint(stop["breakpoint_id"])
    assert read(debug, 0, 0x450, 2) == bytes([x + 1, y])
    pos = y * 80 + x
    assert read(debug, 0xb800, 0, 4000)[::2] == before[:pos] + key.encode() + before[pos + 1:]
    exited(run(debug), ord(key), psp)


def test_echo_after_hot_and_cold_idle_return(tmp_path, echo_backend):
    # MOV AX,015Ah / INT 21h / MOV AH,4Ch / INT 21h
    path = create_project(tmp_path, bytes.fromhex("b85a01 cd21 b44c cd21"))
    with Project(path) as project, project.debugger(echo_backend, tmp_path, backend="dosbox") as first:
        producer = first.rpc.process
        psp = int(first.registers()["segments"]["ds"], 16)
        assert run(first)["outcome"] == "guest_time"
        idle = at_idle_iret(first, psp, 1)
        artifact = first.save_state()["artifact"]
        first.load_state(artifact)
        assert at_idle_iret(first, psp, 1) == idle
        echo_once(first, psp, "k")
    assert producer.poll() == 0
    with Project(path) as project, project.debugger(echo_backend, tmp_path, backend="dosbox") as other:
        receiver = other.rpc.process
        assert other.load_state(artifact)["dos_process_identity_bound"] is True
        assert at_idle_iret(other, psp, 1) == idle
        assert run(other)["outcome"] == "guest_time"
        at_idle_iret(other, psp, 1)
        echo_once(other, psp, "m")
    assert receiver.poll() == 0


def test_redirected_echo_read_still_uses_the_original_dos_handler(tmp_path, echo_backend):
    text = tmp_path / "INPUT.TXT"
    text.write_bytes(b"Z")
    # Open an existing file, duplicate it to stdin, read with echo and exit with AL.
    code = bytes.fromhex("ba2001 b8003d cd21 89c3 31c9 b446 cd21 b401 cd21 b44c cd21")
    path = create_project(tmp_path, code.ljust(32, b"\0") + b"INPUT.TXT\0")
    with Project(path) as project, project.debugger(echo_backend, tmp_path, backend="dosbox") as debug:
        owner = debug.rpc.process
        psp = int(debug.registers()["segments"]["ds"], 16)
        exited(run(debug), ord("Z"), psp)
    assert owner.poll() == 0 and text.read_bytes() == b"Z"
