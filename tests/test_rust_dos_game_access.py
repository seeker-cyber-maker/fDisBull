"""Source-assisted instruction access comparison on the original CC0 Minimal Snake."""
import os
import shutil
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack

import pytest

from fdisbull.project import Project


SOURCE = Path(__file__).parents[1] / "fixtures/freeware-games/snake/original/learner/SNAKE.EXE"


def _words(session, offset, count):
    data = session.memory(f"107a:{offset:04x}", length=count * 2)["hex"]
    return unpack(f"<{count}H", bytes.fromhex(data))


def _position(session, rust):
    # Original SNAKE.MAP gives MAIN_LOOP, SNAKE_STEP and DGROUP (007A).
    # Feed four manual steps to the paused game. Stop before it eats cell 312.
    main = session.breakpoint("1000:004d")
    assert session.run(timeout_ms=10000)["outcome"] == "breakpoint"
    session.delete_breakpoint(main["breakpoint_id"])
    step = session.breakpoint("1000:0176")
    for head in range(308, 312):
        if rust:
            # A scheduled release can leave a pending input at the breakpoint.
            session.keyboard_key_up(session.keyboard_key_down("n")["lease"])
        else:
            session.keyboard_press("n")
        result = session.run(timeout_ms=10000)
        assert result["outcome"] == "breakpoint", result["outcome"]
        assert int(session.registers()["ip"], 16) == 0x176
        assert _words(session, 0, 3) == (head, head - 1, head - 2)
    session.delete_breakpoint(step["breakpoint_id"])


# The initial food is four squares right of the head. No occupied cell
# matches the first new food candidate, so the scan requires no retries.
SEED = (0x1234 * 25173 + 13849) & 0xffff
FOOD = SEED % 600
# Original instruction IP, stopped IP, DGROUP offset, previous word, new word.
WRITES = [
    (0x187, 0x18b, 0x4be, 3, 4),           # tick
    (0x245, 0x249, 0x4b0, 3, 4),           # length
    (0x249, 0x24d, 0x4ba, 0, 1),           # score
    (0x25a, 0x25e, 6, 0, 309),             # copy tail first
    (0x25a, 0x25e, 4, 309, 310),
    (0x25a, 0x25e, 2, 310, 311),
    (0x266, 0x269, 0, 311, 312),           # write head
    (0x2b2, 0x2b5, 0x4bc, 0x1234, SEED),
    (0x2d2, 0x2d6, 0x4c8, 312, FOOD),
]


def _exercise(session, rust):
    _position(session, rust)
    view = "instruction" if rust else "static"
    for offset, size in ((0, 8), (0x4b0, 2), (0x4ba, 6), (0x4c8, 2)):
        session.breakpoint(f"107a:{offset:04x}", length=size, access="w", view=view)
    observations = []
    for site, ip, offset, old, new in WRITES:
        assert _words(session, offset, 1) == (old,)
        stop = session.run(timeout_ms=60000)
        assert stop["outcome"] == "breakpoint"
        assert int(session.registers()["ip"], 16) == ip
        assert _words(session, offset, 1) == (new,)
        observations.append((_words(session, 0, 4), _words(session, 0x4b0, 8), _words(session, 0x4c8, 1)))
        if rust:
            event = stop["stop_reason"]["data_access"]
            assert int(event["project_instruction"], 16) == 0x10000 + site
            assert (event["segment"], event["offset"], event["length"]) == ("ds", offset, 2)
            assert event["access"] == ("rw" if site in (0x187, 0x245, 0x249) else "w")
            assert event["before_hex"] == pack("<H", old).hex()
            assert event["after_hex"] == pack("<H", new).hex()
            assert event["changed"] and not event["hardware_bus_observed"]
    assert observations[-1] == ((312, 311, 310, 309), (4, 1, 1, 1, 0, 1, SEED, 4), (FOOD,))
    return observations


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires RUST_DOS_BIN and FDISBULL_DOSBOX")
@pytest.mark.parametrize("real_mode", [False, True])
def test_snake_growth_data_stops(tmp_path, real_mode):
    game = tmp_path / "guest"
    game.mkdir()
    path = shutil.copyfile(SOURCE, game / SOURCE.name)
    assert sha256(path.read_bytes()).hexdigest() == "f8b672501f85d2b3feae0fb8acae626cbff96b8f3e4fccee6a3eb1746031d9be"
    with Project.create(tmp_path / "snake.fdb", path, load_segment=0x1000) as project:
        project.analyze()
        trials = []
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            executable = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(executable, game, backend=backend, deterministic=rust,
                                  real_mode=real_mode and rust) as session:
                trials.append(_exercise(session, rust))
        assert trials[0] == trials[1]
