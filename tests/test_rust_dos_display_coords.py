"""Opt-in native screenshot clicks observed inside an authored DOS COM guest."""
import os
from struct import unpack

import pytest
from PIL import Image

from fdisbull.project import Project
from fdisbull.debug_script import validate_script
from fdisbull.screenshot_grid import cell_center


def _observer(mode):
    return bytes.fromhex(
        "eb 06 00 00 00 00 00 00 "  # jump over press counter, CX, DX
        f"b8 {mode:02x} 00 cd 10 31 c0 cd 33 "  # set mode, reset mouse
        "b8 03 00 cd 33 85 db 74 f7 "  # wait for a button
        "89 0e 04 01 89 16 06 01 ff 06 02 01 "  # save coordinates, increment
        "b8 03 00 cd 33 85 db 75 f7 eb e0"  # wait for release before rearming
    )


@pytest.mark.parametrize("backend,env", [("dosbox", "FDISBULL_DOSBOX"), ("rust-dos", "RUST_DOS_BIN")])
@pytest.mark.parametrize("mode", [0x03, 0x12], ids=["text", "vga"])
def test_guest_display_coordinates(tmp_path, backend, env, mode):
    if not os.environ.get(env):
        pytest.skip(f"requires {env}")
    game = tmp_path / "game"
    game.mkdir()
    path = game / "OBS.COM"
    path.write_bytes(_observer(mode))
    rust = backend == "rust-dos"
    with Project.create(tmp_path / "obs.fdb", path, image="com") as project:
        with project.debugger(os.environ[env], game, backend=backend, deterministic=rust) as session:
            session.run(guest_ms=250, timeout_ms=8000)
            frame = session.screenshot("base.png")
            project.debug_export(frame["artifact"], tmp_path / "base.png")
            with Image.open(tmp_path / "base.png") as png:
                width, height = png.size

            if mode == 0x12:
                assert (width, height) == (640, 480)
                points = [(0, 0), (160, 120), (320, 240), (480, 360), (639, 479), (17, 29), (631, 463)]
                expected = points
            else:
                # Character cells are 8 or 9 pixels wide. The native drivers
                # differ in rounding at the center boundary and within cells.
                assert (width, height) == (640 if rust else 720, 400)
                cells = [(0, 0), (20, 6), (40, 12), (60, 18), (79, 24)]
                points = [(col * (width // 80) + 4, row * 16 + 8) for col, row in cells]
                points += [(width // 2, 200), (width - 1, 399)]
                expected = ([(4, 4), (164, 52), (324, 100), (484, 148), (636, 196), (320, 100), (639, 199)]
                            if rust else
                            [(0, 0), (160, 48), (320, 96), (480, 144), (632, 192), (312, 96), (632, 192)])

            if mode == 0x03:
                with pytest.raises(ValueError, match="whole cells"):
                    session.click_frame(0, 0, cell_grid=[79, 25])
            for index, (x, y) in enumerate(points):
                if mode == 0x03 and index < len(cells):
                    col, row = cells[index]
                    result = session.script({"format": "fdisbull-script-1", "steps": [
                        {"op": "click-frame", "x": col, "y": row, "cell_grid": [80, 25], "hold_ms": 30}
                    ]})
                    assert result["ok"], result["error"]
                    action = result["steps"][0]["result"]
                    assert action["cell"] == dict(column=col, row=row, columns=80, rows=25, width=width // 80, height=16)
                else:
                    action = session.click_frame(x, y, hold_ms=30)
                    assert "cell" not in action
                assert (action["x"], action["y"]) == (x, y)
                assert action["frame"]["metadata"]["coordinate_grid"]["target"] == [x, y]
                session.run(guest_ms=140, timeout_ms=8000)
                raw = session.memory("1000:0102", length=6)["hex"]
                presses, cx, dx = unpack("<HHH", bytes.fromhex(raw))
                assert presses == index + 1
                assert (cx, dx) == expected[index], (x, y)
                if mode == 0x03 and index < len(cells):
                    assert (cx // 8, dx // 8) == cells[index]


@pytest.mark.parametrize("grid,x,y", [
    ([0, 25], 0, 0), ([80, False], 0, 0), ([80, 25], True, 0),
    ([80], 0, 0), ([80, 25], 80, 0), ([80, 25], 0, 25), ([80, 25], 1, -1),
    ([0.5, 2], 0, 0), ([4097, 25], 0, 0), ("guess", 0, 0),
])
def test_bad_cell_target_is_refused_by_saved_script_preflight(grid, x, y):
    with pytest.raises(ValueError):
        validate_script({"format": "fdisbull-script-1", "steps": [
            {"op": "click-frame", "x": 1, "y": 1},
            {"op": "click-frame", "x": x, "y": y, "cell_grid": grid},
        ]})


def test_cell_mapping_requires_integral_geometry():
    for shape in [(640, 401), (641, 400), (40, 25), (0, 400)]:
        with pytest.raises(ValueError, match="whole cells"):
            cell_center([80, 25], 0, 0, dict(width=shape[0], height=shape[1]))
