"""Replay a persisted two-player match in the repository's Unlicense ATTT.COM."""
import os
import shutil
from pathlib import Path

import pytest

from fdisbull.project import Project


def _match():
    # The original COM starts with a near jump, followed by the nine board
    # characters at 0103. See tic-tac-toe/original/recovered/attt-nasm.asm.
    steps = [{"op": "run", "guest_ms": 250, "timeout_ms": 4000}]
    for index, (key, board) in enumerate([
        ("q", "x        "),
        ("7", "x        "),  # O cannot take X's occupied corner.
        ("4", "x  o     "),
        ("w", "xx o     "),
        ("5", "xx oo    "),
        ("e", "xxxoo    "),
    ]):
        steps.extend([
            {"op": "keyboard.press", "key": key},
            {"op": "run", "guest_ms": 200, "timeout_ms": 4000},
            {"op": "memory", "address": "1000:0103", "length": 9, "as": f"board{index}"},
            {"op": "assert", "value": f"$board{index}.hex", "equals": board.encode().hex()},
        ])
    steps.extend([
        # playerWon, playerStarts, cumulative X and O wins, turnCount.
        {"op": "memory", "address": "1000:0111", "length": 5, "as": "outcome"},
        {"op": "assert", "value": "$outcome.hex", "equals": "0101010005"},
        {"op": "screen-text"},
    ])
    return {"format": "fdisbull-script-1", "backend": "rust-dos", "steps": steps}


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
def test_native_saved_tic_tac_toe_match(tmp_path):
    source = Path(__file__).parents[1] / "fixtures/freeware-games/tic-tac-toe/original/learner/ATTT.COM"
    game = tmp_path / "game"
    game.mkdir()
    binary = shutil.copyfile(source, game / source.name)
    database = tmp_path / "match.fdb"
    with Project.create(database, binary, image="com") as project:
        saved = project.debug_save_script("match.json", _match())

    with Project(database) as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos") as session:
            opening = session.save_state()["artifact"]

            def play():
                report = session.script(script_id=saved["script_id"])
                assert report["ok"], report["error"]
                assert report["script_sha256"] == saved["sha256"]
                display = report["steps"][-1]["result"]["text"]
                assert display.split() == ["1", "PLAYER", "1", "0", "WINS"]
                return display

            first = play()
            session.load_state(opening)
            assert play() == first
