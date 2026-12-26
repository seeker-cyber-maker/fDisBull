"""Source-assisted gameplay regression for the CC0 Minimal Snake DOS MZ."""
import os
import shutil
from pathlib import Path
from struct import pack

import pytest

from fdisbull.project import Project


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
def test_native_snake_growth_turn_reset(tmp_path):
    source = Path(__file__).parents[1] / "fixtures/freeware-games/snake/original/learner/SNAKE.EXE"
    game = tmp_path / "game"
    game.mkdir()
    binary = shutil.copyfile(source, game / source.name)
    # SNAKE.MAP places data at paragraph 007A relative to the MZ load segment.
    with Project.create(tmp_path / "snake.fdb", binary, load_segment=0x1000) as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos") as session:
            def frame(number, key=None):
                if key:
                    session.keyboard_press(key)
                result = session.wait(
                    {"frame": {"kind": "memory", "address": "107A:04C4", "length": 2}},
                    {"observation": "frame", "equals": pack("<H", number).hex()},
                    guest_ms=1500, slice_ms=100, timeout_ms=5000,
                )
                assert result["matched"], result["outcome"]

            def words(offset, *values):
                actual = session.memory(f"107A:{offset:04X}", length=2 * len(values))
                assert actual["hex"] == pack(f"<{len(values)}H", *values).hex()

            frame(1)
            words(0, 308, 307, 306)
            for tick in range(1, 5):
                frame(tick + 1, "n")
                words(0, 308 + tick, 307 + tick, 306 + tick)

            words(0, 312, 311, 310, 309)
            # length, direction, pending, paused, status, score, RNG, tick.
            words(0x4B0, 4, 1, 1, 1, 0, 1, 10589, 4)
            words(0x4C8, 389)

            frame(6, "w")
            words(0x4B2, 1, 0)
            words(0x4CA, 1)
            frame(7, "n")
            words(0, 282, 312, 311, 310)
            words(0x4B0, 4, 0, 0, 1, 0, 1, 10589, 5)
            # Resume automatic movement from (12,9). Nine legal steps reach
            # the top row, then the tenth hits the wall without moving.
            session.keyboard_press("p")
            dead = session.wait(
                {"paused_status": {"kind": "memory", "address": "107A:04B6", "length": 4}},
                {"observation": "paused_status", "equals": "01000100"},
                guest_ms=6000, slice_ms=400, timeout_ms=12000,
            )
            assert dead["matched"], dead["outcome"]
            words(0, 12, 42, 72, 102)
            words(0x4B0, 4, 0, 0, 1, 1, 1, 10589, 15)

            frame(1, "r")
            words(0, 308, 307, 306)
            words(0x4B0, 3, 1, 1, 1, 0, 0, 0x1234, 0)
            words(0x4C8, 312)
            session.keyboard_press("esc")
            end = session.run(timeout_ms=4000)
            assert end["outcome"] == "guest_exit"
            assert end["status"]["stop"]["exit"]["code"] == 0
