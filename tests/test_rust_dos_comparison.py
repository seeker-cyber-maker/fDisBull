"""Compare visible game state at identical scripted observation points."""
import os
import shutil
from pathlib import Path

import pytest

from fdisbull.project import Project
from test_rust_dos_game_route import _match


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires RUST_DOS_BIN and FDISBULL_DOSBOX")
def test_tic_tac_toe_board_and_score_agree(tmp_path):
    source = Path(__file__).parents[1] / "fixtures/freeware-games/tic-tac-toe/original/learner/ATTT.COM"
    game = tmp_path / "game"
    game.mkdir()
    binary = shutil.copyfile(source, game / source.name)
    script = _match()
    del script["backend"]
    assert script["steps"].pop() == {"op": "screen-text"}  # Rust-DOS-specific observation
    with Project.create(tmp_path / "comparison.fdb", binary, image="com") as project:
        def play(backend, executable, **options):
            with project.debugger(executable, game, backend=backend, **options) as session:
                report = session.script(script=script)
                assert report["ok"], report["error"]
                return [s["result"]["hex"] for s in report["steps"] if s["op"] == "memory"]

        expected = play("dosbox", os.environ["FDISBULL_DOSBOX"])
        assert len(expected) == 7
        assert play("rust-dos", os.environ["RUST_DOS_BIN"], deterministic=True) == expected
