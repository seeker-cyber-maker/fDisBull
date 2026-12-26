"""One unmodified game route and all three scorecard stops on both DOS debuggers."""

from hashlib import sha256
import os
from pathlib import Path
import shutil
from struct import pack

import pytest

from fdisbull.project import Project


SOURCE = Path(__file__).parents[1] / "fixtures/freeware-games/five-dice/original/learner/DICE.COM"


def _game():
    # Each original prompt is at 01C2. The instruction at 020B follows
    # the total update, before the game advances to the next turn.
    keys = "4r13rrsss"
    steps = [
        {"op": "breakpoint", "address": "1000:01c2", "as": "prompt"},
        {"op": "breakpoint", "address": "1000:020b", "as": "score"},
    ]
    seed, total, scores = 12345, 0, [0] * 3
    turn, rolls, mask, dice = 0, 0, 0, [0] * 5

    def stop(offset):
        expected = pack("<5H8B", seed, total, *scores, turn, rolls, mask, *dice)
        steps.extend([
            {"op": "run", "timeout_ms": 8000, "expect": "breakpoint"},
            {"op": "registers", "as": "regs"},
            {"op": "assert", "value": "$regs.project_address", "equals": hex(0x10000 + offset)},
            {"op": "memory", "address": "1000:03c9", "length": 18, "as": "card"},
            {"op": "assert", "value": "$card.hex", "equals": expected.hex()},
        ])

    def roll():
        nonlocal seed, rolls
        if rolls == 3:
            return
        for i in range(5):
            if not mask >> i & 1:
                seed = (seed * 25173 + 13849) & 0xffff
                dice[i] = seed % 6 + 1
        rolls += 1

    # The CC0 fixture's published oracle defines the scoring and generator.
    roll()
    stop(0x1c2)
    steps.append({"op": "keyboard.type", "text": keys})
    for key in keys:
        if key == "r":
            roll()
        elif key == "s":
            value = (sum(dice), 2 * max((d for d in dice if dice.count(d) >= 2), default=0),
                     50 if len(set(dice)) == 1 else 0)[turn]
            total += value
            scores[turn] = value
            stop(0x20b)
            turn += 1
            if turn == 3:
                break
            rolls = mask = 0
            roll()
        else:
            mask ^= 1 << (int(key) - 1)
        stop(0x1c2)
    assert scores == [29, 12, 0] and total == 41
    steps.extend([
        {"op": "delete-breakpoint", "breakpoint_id": "$prompt.breakpoint_id"},
        {"op": "delete-breakpoint", "breakpoint_id": "$score.breakpoint_id"},
        {"op": "run", "timeout_ms": 8000, "expect": "guest_exit", "as": "finished"},
        {"op": "assert", "value": "$finished.stop.exit_code", "equals": 0},
        {"op": "assert", "value": "$finished.stop.guest_exit.resident", "equals": False},
    ])
    return {"format": "fdisbull-script-1", "steps": steps}


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires both DOS debuggers")
def test_persisted_dice_game_to_normal_exit(tmp_path):
    guest = tmp_path / "guest"
    guest.mkdir()
    path = shutil.copyfile(SOURCE, guest / SOURCE.name)
    assert sha256(path.read_bytes()).hexdigest() == "10aa501c3856565427b6a3e48a3488b279778a7a4cd249b10529bd05c9e9bfcb"
    database = tmp_path / "dice.fdb"
    with Project.create(database, path, image="com") as project:
        project.analyze()
        saved = project.debug_save_script("whole-game.json", _game())
    cards = []
    for backend, real in (("dosbox", False), ("rust-dos", False), ("rust-dos", True)):
        rust = backend == "rust-dos"
        exe = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
        with Project(database) as project:
            with project.debugger(exe, guest, backend=backend, deterministic=rust, real_mode=real) as d:
                report = d.script(script_id=saved["script_id"], timeout_ms=60000)
                assert report["ok"], (backend, real, report["error"])
                assert report["script_sha256"] == saved["sha256"]
                observations = [s["result"]["hex"] for s in report["steps"] if s["op"] == "memory"]
                assert len(observations) == 12
                assert observations[5] == observations[6]  # fourth roll refused
                cards.append(observations)
                assert not d.closed
    assert cards[0] == cards[1] == cards[2]
