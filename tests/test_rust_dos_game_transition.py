"""Observe the original CC0 Five Dice scoring its first roll on both emulators."""

import os
import shutil
from hashlib import sha256
from pathlib import Path
from struct import unpack

import pytest

from fdisbull.project import Project


SOURCE = Path(__file__).parents[1] / "fixtures/freeware-games/five-dice/original/learner/DICE.COM"


def _state(session):
    raw = bytes.fromhex(session.memory("1000:03c9", length=18)["hex"])
    # seed, total, three scores (SUM, PAIR, FIVE), turn, rolls, holds, five dice
    return unpack("<5H8B", raw)


def _reach(session, offset):
    point = session.breakpoint(f"1000:{offset:04x}")
    stop = session.run(timeout_ms=10000)
    assert stop["outcome"] == "breakpoint"
    assert int(session.registers()["ip"], 16) == offset
    session.delete_breakpoint(point["breakpoint_id"])


def _roll_writes():
    # From oracle/dice.asm: start at 12345, advance the 16-bit LCG once
    # for each unheld die and map its remainder modulo six to faces 1..6.
    seed = 12345
    dice = [0] * 5
    for index in range(5):
        old, seed = seed, (seed * 25173 + 13849) & 0xffff
        yield 0x258, 0x25b, 0x3c9, old, seed, (seed, 0, 0, 0, 0, 0, 0, 0, *dice)
        dice[index] = seed % 6 + 1
        yield 0x264, 0x268, 0x3d6 + index, 0, dice[index], (seed, 0, 0, 0, 0, 0, 0, 0, *dice)
    yield 0x26e, 0x272, 0x3d4, 0, 1, (seed, 0, 0, 0, 0, 0, 1, 0, *dice)


def _score(session, rust):
    _reach(session, 0x240)  # First CALL roll, before any random draws.
    assert _state(session) == (12345,) + (0,) * 12
    view = "instruction" if rust else "static"
    points = [session.breakpoint(address, length=size, access="w", view=view)
              for address, size in (("1000:03c9", 2), ("1000:03d4", 1), ("1000:03d6", 5))]
    observations = []
    for site, ip, offset, old, new, expected in _roll_writes():
        size = 2 if offset == 0x3c9 else 1
        assert session.memory(f"1000:{offset:04x}", length=size)["hex"] == old.to_bytes(size, "little").hex()
        result = session.run(timeout_ms=60000)
        assert result["outcome"] == "breakpoint"
        assert int(session.registers()["ip"], 16) == ip
        state = _state(session)
        assert state == expected
        observations.append((ip, state))
        if rust:
            event = result["stop_reason"]["data_access"]
            assert int(event["project_instruction"], 16) == 0x10000 + site
            assert (event["segment"], event["offset"], event["length"]) == ("ds", offset, size)
            assert event["access"] == ("rw" if site == 0x26e else "w")
            assert event["before_hex"] == old.to_bytes(size, "little").hex()
            assert event["after_hex"] == new.to_bytes(size, "little").hex()
            assert event["changed"] and event["native_fetch"] and not event["hardware_bus_observed"]
    for group in points:
        for point in group["breakpoints"]:
            session.delete_breakpoint(point["breakpoint_id"])
    _reach(session, 0x1c2)  # Before DOS reads the command.
    session.keyboard_press("s")
    _reach(session, 0x20b)  # Immediately after ADD [total],AX.
    card = _state(session)
    dice = observations[-1][1][-5:]
    assert dice == (3, 4, 1, 6, 5)
    assert card == (0x6a42, sum(dice), sum(dice), 0, 0, 0, 1, 0, *dice)
    return observations, card


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires RUST_DOS_BIN and FDISBULL_DOSBOX")
@pytest.mark.parametrize("real_mode", [False, True])
def test_original_five_dice_sum_transition(tmp_path, real_mode):
    guest = tmp_path / "guest"
    guest.mkdir()
    path = shutil.copyfile(SOURCE, guest / SOURCE.name)
    assert sha256(path.read_bytes()).hexdigest() == "10aa501c3856565427b6a3e48a3488b279778a7a4cd249b10529bd05c9e9bfcb"
    with Project.create(tmp_path / "dice.fdb", path, image="com") as project:
        project.analyze()
        trials = []
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            executable = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(executable, guest, backend=backend, deterministic=rust,
                                  real_mode=rust and real_mode) as session:
                if rust:
                    assert session.registers()["native_cpu_mode"] == ("real" if real_mode else "v86")
                trials.append(_score(session, rust))
        assert trials[0] == trials[1]
