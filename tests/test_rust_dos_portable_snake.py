"""A saved DOS MZ route checks input, RAM and all 600 board centers independently."""
from hashlib import sha256
import os
from pathlib import Path
import shutil
from struct import pack, unpack

import pytest

from fdisbull.project import Project


SOURCE = Path(__file__).parents[1] / "fixtures/freeware-games/snake/original/learner/SNAKE.EXE"
GRID = [320, 200]
CENTERS = [[11 + 8 * (index % 30), 27 + 8 * (index // 30)] for index in range(600)]
CONTROLS = {"step": (280, 154), "up": (292, 50), "restart": (280, 178)}
ACTIONS = (None, "step", "n", "n", "step", "up", "step", "restart")
# Four DGROUP words, tick count, key and mouse events after each action and
# parking click. The turn queues a direction before moving. Restart zeroes
# the event counters, then the final parking click counts as one mouse edge.
STOPS = (
    ((308, 307, 306, 0),   0, 0, 1),
    ((309, 308, 307, 0),   1, 0, 3),
    ((310, 309, 308, 0),   2, 1, 4),
    ((311, 310, 309, 0),   3, 2, 5),
    ((312, 311, 310, 309), 4, 2, 7),
    ((312, 311, 310, 309), 4, 2, 9),
    ((282, 312, 311, 310), 5, 2, 11),
    ((308, 307, 306, 0),   0, 0, 1),
)


def _game():
    steps = []

    def click(x, y):
        steps.append({"op": "click-frame", "cell_grid": GRID, "x": x, "y": y, "hold_ms": 40})

    def wait():
        steps.append({"op": "run", "guest_ms": 200, "timeout_ms": 6000})

    for index, action in enumerate(ACTIONS):
        if action in CONTROLS:
            click(*CONTROLS[action])
        elif action:
            steps.append({"op": "keyboard.press", "key": action})
        wait()
        # The shell stores its latest INT 33h buttons, X and Y next to last_tick.
        steps.append({"op": "memory", "address": "107a:04ce", "length": 6, "as": "mouse"})
        # Park both visible cursors above the board. This real click is counted
        # by the game even though it requests no control.
        click(16, 4)
        wait()
        steps.extend([
            {"op": "memory", "address": "107a:0000", "length": 8, "as": "body"},
            {"op": "memory", "address": "107a:04b0", "length": 28, "as": "game"},
            {"op": "frame-probe", "cell_grid": GRID, "points": CENTERS, "mode13h": True, "as": "cells"},
        ])
        head = STOPS[index][0][0]
        steps.extend([
            {"op": "assert", "value": "$cells.samples." + str(head) + ".rgb6", "equals": [21, 63, 21]},
            {"op": "assert", "value": "$cells.samples." + str(head) + ".cell", "equals": CENTERS[head]},
        ])
    steps.extend([
        {"op": "keyboard.press", "key": "esc"},
        {"op": "run", "expect": "guest_exit", "timeout_ms": 5000, "as": "end"},
        {"op": "assert", "value": "$end.stop.exit_code", "equals": 0},
    ])
    return {"format": "fdisbull-script-1", "steps": steps}


def _observations(report):
    assert report["ok"], report["error"]
    memories = [bytes.fromhex(s["result"]["hex"]) for s in report["steps"] if s["op"] == "memory"]
    frames = [s["result"] for s in report["steps"] if s["op"] == "frame-probe"]
    assert len(frames) == len(ACTIONS) and len(memories) == 3 * len(ACTIONS)
    result = []
    for i, (frame, action, stop) in enumerate(zip(frames, ACTIONS, STOPS, strict=True)):
        pointer, body, game = memories[3*i:3*i+3]
        if action is not None:
            assert unpack("<3H", pointer) == (0, *CONTROLS.get(action, (16, 4)))
        cells, tick, keys, clicks = stop
        growth = int(tick >= 4)
        length = 3 + growth
        seed = (0x1234 * 25173 + 13849) & 0xffff if growth else 0x1234
        food = seed % 600 if growth else 312
        assert body == pack("<4H", *cells)
        assert game == pack("<14H", length, int(i != 6), int(i not in (5, 6)), 1, 0,
                            growth, seed, tick, keys, clicks, 1 if action == "restart" else i + 1,
                            1, food, int(action == "up"))
        # The game draws a 7x7 square in each occupied 8x8 tile. Compare the
        # actual center of every tile, including all the expected empty ones.
        expected = [[0, 0, 0]] * 600
        expected[cells[0]] = [21, 63, 21]
        for index in cells[1:length]:
            expected[index] = [0, 42, 0]
        expected[food] = [63, 21, 21]
        samples = frame["samples"]
        assert [s["cell"] for s in samples] == CENTERS
        assert [s["rgb6"] for s in samples] == expected
        # Check the current guest bytes independently. Equal RGB values can
        # come from different slots even on a conventional linear VGA plane.
        indices = [0] * 600
        indices[cells[0]] = 10
        for index in cells[1:length]:
            indices[index] = 2
        indices[food] = 12
        assert [s["vram_byte"] for s in samples] == indices
        assert [s["vram_offset"] for s in samples] == [320*y+x for x, y in CENTERS]
        if frame["mode13h"]["dac"] is not None:
            assert [s["dac_rgb"] for s in samples] == expected
            assert all(s["dac_matches_rgb"] for s in samples)
        scale = frame["width"] // 320
        assert scale in (1, 2) and (frame["width"], frame["height"]) == (320 * scale, 200 * scale)
        for sample, (x, y) in zip(samples, CENTERS, strict=True):
            assert (sample["x"], sample["y"]) == (x * scale + scale // 2, y * scale + scale // 2)
            assert sample["rgb6"] == [value >> 2 for value in sample["rgb"]]
        result.append((body, game, [s["rgb6"] for s in samples]))
    return result


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires both DOS debuggers")
def test_saved_mz_board_and_input(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    binary = shutil.copyfile(SOURCE, game / SOURCE.name)
    assert sha256(binary.read_bytes()).hexdigest() == "f8b672501f85d2b3feae0fb8acae626cbff96b8f3e4fccee6a3eb1746031d9be"
    db = tmp_path / "snake.fdb"
    with Project.create(db, binary, load_segment=0x1000) as p:
        p.analyze()
        saved = p.debug_save_script("snake.json", _game())
    readings = []
    for backend, real in [("dosbox", False), ("rust-dos", False), ("rust-dos", True)]:
        rust = backend == "rust-dos"
        exe = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
        with Project(db) as p:
            with p.debugger(exe, game, backend=backend, deterministic=rust, real_mode=real) as d:
                report = d.script(script_id=saved["script_id"], timeout_ms=60000)
                assert report["script_sha256"] == saved["sha256"]
                readings.append(_observations(report))
    assert readings[0] == readings[1] == readings[2]
