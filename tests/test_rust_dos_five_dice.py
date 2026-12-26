"""Opt-in gameplay check for the repository's original CC0 Five Dice fixture."""

import os
import re
import shutil
from pathlib import Path

import pytest

from fdisbull.project import Project


def _turn(session, heading, *, held=False):
    # The DOS text display retains earlier prompts. Only read the latest panel.
    mask = "1 0 0 0 0" if held else "0 0 0 0 0"
    for _ in range(12):
        result = session.run(guest_ms=100, timeout_ms=2000)
        panel = session.screen_text()["text"].rsplit("FIVE DICE - ", 1)[-1]
        if (panel.startswith(heading) and f"Hold:  {mask}" in panel
                and panel.rstrip().endswith("S score:")):
            dice = [int(d) for d in re.search(r"Dice: +([1-6 ]+)", panel)[1].split()]
            assert len(dice) == 5
            return dice, int(re.search(r"Total: +(\d+)", panel)[1])
        if result["outcome"] != "guest_time":
            break
    pytest.fail(f"Expected {heading} with hold mask {mask}, got {result['outcome']}: {panel}")


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
def test_native_five_dice_complete_game(tmp_path):
    source = Path(__file__).parents[1] / "fixtures/freeware-games/five-dice/original/learner/DICE.COM"
    game = tmp_path / "game"
    game.mkdir()
    binary = shutil.copyfile(source, game / source.name)
    with Project.create(tmp_path / "dice.fdb", binary, image="com") as project:
        project.analyze()
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos") as session:
            assert session.registers()["project_address"] == "0x10100"
            first = "turn 1 category SUM roll 1"
            initial, total = _turn(session, first)
            assert total == 0
            session.keyboard_press("1")
            assert _turn(session, first, held=True) == (initial, 0)
            session.keyboard_press("r")
            rolled, _ = _turn(session, "turn 1 category SUM roll 2", held=True)
            assert rolled[0] == initial[0]

            session.keyboard_press("s")
            pair, total = _turn(session, "turn 2 category PAIR roll 1")
            assert total == sum(rolled)
            session.keyboard_press("s")
            five, subtotal = _turn(session, "turn 3 category FIVE roll 1")
            assert subtotal == total + 2 * max((d for d in pair if pair.count(d) >= 2), default=0)
            session.keyboard_press("s")
            end = session.run(timeout_ms=5000)
            assert end["outcome"] == "guest_exit"
            assert end["status"]["stop"]["exit"]["code"] == 0
            final = subtotal + (50 if len(set(five)) == 1 else 0)
            assert re.search(rf"Game over! Total: {final}\b", session.screen_text()["text"])
