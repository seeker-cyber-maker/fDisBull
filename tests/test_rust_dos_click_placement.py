"""Exercise saved and direct mouse requests and check both INT 33h edges."""
import json
import os
from struct import unpack

import pytest
from PIL import Image

from fdisbull.cli import respond
from fdisbull.debugger import DebugWorkspace
from fdisbull.project import Project
from rust_dos_mouse_grid import mouse_grid


def _profile(lane, variable):
    skip = pytest.mark.skipif(not os.environ.get(variable), reason="requires " + variable)
    return pytest.param(lane, variable, marks=skip, id=lane)


DISPLAYS = [
    pytest.param((3, [80, 25], (8, 8), (9, 16), (8, 16)), id="text"),
    pytest.param((0x13, [320, 200], (2, 1), (1, 1), (2, 2)), id="mode13h"),
    pytest.param((0x12, [640, 480], (1, 1), (1, 1), (1, 1)), id="mode12h"),
]


@pytest.fixture(scope="module", params=DISPLAYS)
def saved_grid(request, tmp_path_factory):
    # The driver's coordinate units and the two physical cell sizes differ.
    mode, grid, units, dos_cell, rust_cell = request.param
    root = tmp_path_factory.mktemp("mouse")
    game = root / "game"
    game.mkdir()
    program = game / "MGRID.COM"
    program.write_bytes(mouse_grid(mode))
    database = root / "grid.fdb"
    cols, rows = grid
    targets = [(0, 0, "left"), (cols - 1, rows - 1, "right"), (cols // 2, rows // 2, "middle")]
    read = dict(op="memory", address="1000:0102", length=46)
    steps = [dict(op="run", guest_ms=250), read]
    for x, y, button in targets:
        steps.extend([
            dict(op="click-frame", x=x, y=y, cell_grid=grid, button=button, placement="dosbox"),
            dict(op="run", guest_ms=175), read,
        ])
    if mode == 3:
        # The old center default is visibly distinct on Rust-DOS text screens.
        steps.extend([dict(op="click-frame", x=20, y=6, cell_grid=grid), dict(op="run", guest_ms=175), read])
    with Project.create(database, program, image="com") as project:
        saved = project.debug_save_script("grid.json", {"format": "fdisbull-script-1", "steps": steps})
    return database, saved, grid, units, dos_cell, rust_cell, targets


def _check_frame(click, grid, cell, x, y, placement, center):
    cols, rows = grid
    w, h = cell
    target = [x * w + (w // 2 if center else 0), y * h + (h // 2 if center else 0)]
    assert click["placement"] == placement
    assert click["cell"] == dict(column=x, row=y, columns=cols, rows=rows, width=w, height=h)
    assert [click["x"], click["y"]] == target
    assert click["frame_phase"] == "before_queued_click"
    meta = click["frame"]["metadata"]
    assert (meta["width"], meta["height"]) == (cols * w, rows * h)
    annotation = meta["coordinate_grid"]
    assert annotation["target"] == target and not annotation["resized"]


@pytest.mark.parametrize("lane,variable", [
    _profile("dosbox", "FDISBULL_DOSBOX"),
    _profile("stock-real", "RUST_DOS_BIN"),
    _profile("stock-v86", "RUST_DOS_BIN"),
    _profile("native-real", "FDISBULL_NATIVE_RUST_DOS_BIN"),
    _profile("native-v86", "FDISBULL_NATIVE_RUST_DOS_BIN"),
])
def test_saved_click_placement(tmp_path, saved_grid, lane, variable):
    exe = os.environ[variable]
    db, saved, grid, (dx, dy), dos_cell, rust_cell, targets = saved_grid
    dos = lane == "dosbox"
    cell = dos_cell if dos else rust_cell
    options = dict(backend="dosbox") if dos else dict(
        backend="rust-dos", deterministic=True, real_mode=lane.endswith("-real"),
        native_extensions=lane.startswith("native-"))
    with Project(db) as project, project.debugger(exe, db.parent / "game", **options) as session:
        if not dos:
            assert session.registers()["native_cpu_mode"] == lane.split("-")[1]
            capabilities = session.status()["capabilities"]
            assert capabilities["native_extensions"] is lane.startswith("native-")
            assert capabilities["click_frame_placement"] == {
                "default": "center", "dosbox": [[80, 25], [320, 200], [640, 480]],
            }
        report = session.script(script_id=saved["script_id"])
        assert report["ok"], report["error"]
        assert report["script_sha256"] == saved["sha256"] and report["run"] == session.run_id
    assert session.closed
    clicks = [s["result"] for s in report["steps"] if s["op"] == "click-frame"]
    readings = [unpack("<23H", bytes.fromhex(s["result"]["hex"])) for s in report["steps"] if s["op"] == "memory"]
    assert len(clicks) == (4 if grid == [80, 25] else 3)
    assert len(readings) == len(clicks) + 1
    assert all(words[:3] == (0xffff, 3, 0) for words in readings)
    # Each button has two independent (count, CX, DX) records. Check all
    # buttons after every action so swapped buttons or extra edges fail.
    expected = [0] * 18
    assert readings[0][5:] == tuple(expected)
    for i, (x, y, button) in enumerate(targets):
        _check_frame(clicks[i], grid, cell, x, y, "dosbox", center=dos)
        expected[6*i:6*i + 6] = [1, x * dx, y * dy] * 2
        assert readings[i + 1][5:] == tuple(expected), button
    if grid == [80, 25]:
        _check_frame(clicks[3], grid, cell, 20, 6, "center", center=True)
        expected[:6] = [2, 160, 48] * 2 if dos else [2, 164, 52] * 2
        assert readings[4][5:] == tuple(expected)

    # Inspect the persisted marks, including clipped arms at the edges.
    with Project(db) as project:
        runs = {run["id"]: run for run in project.debug_runs()["runs"]}
        assert runs[report["run"]]["ended"]
        for index, click in enumerate(clicks):
            path = tmp_path / f"mark-{index}.png"
            project.debug_export(click["frame"]["artifact"], path)
            with Image.open(path) as image:
                x, y = click["x"], click["y"]
                for delta in range(-7, 8):
                    for u, v in ((x + delta, y), (x, y + delta)):
                        if 0 <= u < image.width and 0 <= v < image.height:
                            assert image.getpixel((u, v)) == (255, 90, 180)


@pytest.mark.parametrize("display", DISPLAYS)
@pytest.mark.parametrize("lane,variable", [
    _profile("dosbox", "FDISBULL_DOSBOX"),
    _profile("ordinary", "RUST_DOS_BIN"),
    _profile("native", "FDISBULL_NATIVE_RUST_DOS_BIN"),
])
def test_foreground_click_with_default_clock(tmp_path, display, lane, variable):
    mode, grid, (dx, dy), dos_cell, rust_cell = display
    dos = lane == "dosbox"
    game = tmp_path / "guest"
    game.mkdir()
    program = game / "MGRID.COM"
    # A blinking BIOS cursor can change the paused frame between capture and click.
    program.write_bytes(mouse_grid(mode, hide_text_cursor=True))
    db = tmp_path / "grid.fdb"
    with Project.create(db, program, image="com"):
        pass
    workspace = DebugWorkspace()
    params = {}

    def request(method, **args):
        message = {"id": 7, "method": method, "params": {**params, **args}}
        reply = respond(json.loads(json.dumps(message)), str(db), workspace)
        assert reply["ok"] and reply["id"] == 7, reply
        return reply["result"]

    try:
        backend = "dosbox" if dos else "rust-dos"
        launch = request("debug-launch", backend=backend, executable=os.environ[variable],
                         game_dir=str(game), native_extensions=lane == "native")
        params["run"] = launch["run"]
        assert request("debug-run", guest_ms=250, timeout_ms=8000)["outcome"] == "guest_time"
        result = request("debug-click-frame", x=3, y=4, cell_grid=grid, placement="dosbox")
        _check_frame(result, grid, dos_cell if dos else rust_cell, 3, 4, "dosbox", center=dos)
        if dos:
            assert result["click"]["accepted"]
        else:
            assert result["click"]["delivered"] and not result["click"]["held"]
        assert request("debug-run", guest_ms=175, timeout_ms=8000)["outcome"] == "guest_time"
        reading = request("debug-memory", address="1000:0102", length=46)
        words = unpack("<23H", bytes.fromhex(reading["hex"]))
        assert words == (0xffff, 3, 0, 3*dx, 4*dy) + (1, 3*dx, 4*dy)*2 + (0,)*12
        assert request("debug-stop")["process_reaped"]
    finally:
        workspace.close()
