"""Offline click placement and saved-script preflight for both DOS backends."""
import pytest

from fdisbull.debug_script import execute_script, validate_script
from fdisbull.debugger import DebugSession
from fdisbull.rust_dos_backend import RustDOSSession


@pytest.fixture(params=["dosbox", "rust-dos"])
def session(request):
    rust = request.param == "rust-dos"

    class Recorder:
        backend_name = request.param
        run_id = 1
        click_frame = RustDOSSession.click_frame if rust else DebugSession.click_frame

        def __init__(self):
            self.project = self
            self.calls = []
            self.meta = dict(width=640 if rust else 720, height=400, mode_id=51, frame_id=72)
            if rust:
                self.meta["video_mode"] = 0x03

        def screenshot(self, name):
            self.calls.append("capture")
            return dict(artifact=7, metadata=self.meta.copy())

        def debug_grid(self, artifact, *, target, **kwargs):
            self.calls.append(("grid", artifact, target))
            return dict(artifact=8)

        def click(self, x, y, **kwargs):
            self.calls.append(("click", x, y, kwargs))
            return dict(accepted=True)

        def _event(self, *args):
            pass

        def _artifact(self, name, *args):
            return dict(artifact=name)

    return Recorder()


@pytest.mark.parametrize("grid,mode,dos_size,rust_size,dos_target,rust_target", [
    ([80, 25], 0x03, (720, 400), (640, 400), (31, 72), (24, 64)),
    ([320, 200], 0x13, (320, 200), (640, 400), (3, 4), (6, 8)),
    ([640, 480], 0x12, (640, 480), (640, 480), (3, 4), (3, 4)),
])
def test_dosbox_placement_marks_and_clicks_same_pixel(
        session, grid, mode, dos_size, rust_size, dos_target, rust_target):
    rust = session.backend_name == "rust-dos"
    width, height = rust_size if rust else dos_size
    session.meta.update(width=width, height=height, video_mode=mode)
    x, y = rust_target if rust else dos_target
    result = session.click_frame(3, 4, cell_grid=grid, placement="dosbox", button="right", hold_ms=30)
    assert (result["x"], result["y"], result["placement"]) == (x, y, "dosbox")
    assert result["cell"] == dict(column=3, row=4, columns=grid[0], rows=grid[1],
                                  width=width // grid[0], height=height // grid[1])
    options = dict(button="right", hold_ms=30, mode_id=51)
    if rust:
        options["frame_id"] = 72
    assert session.calls == ["capture", ("grid", 7, [x, y]), ("click", x, y, options)]


def test_default_center_and_native_pixels(session):
    for options in ({}, {"placement": "center"}):
        cell = session.click_frame(3, 4, cell_grid=[16, 10], **options)
        expected_x = 140 if session.backend_name == "rust-dos" else 157
        assert (cell["x"], cell["y"], cell["placement"]) == (expected_x, 180, "center")
    pixel = session.click_frame(3, 4)
    assert (pixel["x"], pixel["y"]) == (3, 4)
    assert "placement" not in pixel and "cell" not in pixel


@pytest.mark.parametrize("problem", ["size", "mode"])
def test_incompatible_capture_cannot_be_marked_or_clicked(session, problem):
    if problem == "size":
        # Both widths divide evenly. Only one belongs to this backend.
        session.meta["width"] = 720 if session.backend_name == "rust-dos" else 640
    else:
        session.meta["video_mode"] = 0x13
    with pytest.raises(ValueError):
        session.click_frame(3, 4, cell_grid=[80, 25], placement="dosbox")
    assert session.calls == ["capture"]


def test_missing_video_mode_is_allowed_only_for_dosbox(session):
    session.meta.pop("video_mode", None)
    if session.backend_name == "rust-dos":
        with pytest.raises(ValueError):
            session.click_frame(3, 4, cell_grid=[80, 25], placement="dosbox")
        assert session.calls == ["capture"]
    else:
        assert session.click_frame(3, 4, cell_grid=[80, 25], placement="dosbox")["x"] == 31


def route(session, **params):
    script = {"format": "fdisbull-script-1", "steps": [
        {"op": "click-frame", "x": 3, "y": 4, "cell_grid": [80, 25], "as": "first"},
        {"op": "click-frame", **params},
    ]}
    if session.backend_name == "rust-dos":
        script["backend"] = "rust-dos"
    return script


@pytest.mark.parametrize("invalid", [
    dict(placement=None), dict(placement="unknown"), dict(placement="$first.placement"),
    dict(cell_grid=None), dict(cell_grid=[16, 10]), dict(cell_grid=[80, 200]),
    dict(x=80), dict(y=True), dict(button="extra"), dict(hold_ms=0),
    dict(hold_ms=1001), dict(hold_ms=True),
])
def test_invalid_request_precedes_capture_and_any_earlier_script_input(session, invalid):
    params = dict(x=3, y=4, placement="dosbox", cell_grid=[80, 25]) | invalid
    if params["cell_grid"] is None:
        del params["cell_grid"]
    with pytest.raises(ValueError):
        session.click_frame(**params)
    script = route(session, **params)
    with pytest.raises(ValueError):
        validate_script(script)
    with pytest.raises(ValueError):
        execute_script(session, script)
    assert session.calls == []


def test_script_accepts_references_to_prior_cell_coordinates(session):
    script = route(session, x="$first.cell.column", y="$first.cell.row",
                   cell_grid=[80, 25], placement="dosbox")
    validate_script(script)
    report = execute_script(session, script)
    assert report["ok"], report["error"]
    result = report["steps"][1]["result"]
    expected = (24, 64) if session.backend_name == "rust-dos" else (31, 72)
    assert result["placement"] == "dosbox"
    assert (result["x"], result["y"]) == expected


@pytest.mark.parametrize("bad", [
    dict(x=-1), dict(y=4096), dict(x=True), dict(button="extra"),
    dict(hold_ms=True), dict(grid_step=1), dict(grid_step=False),
    dict(name="invalid/frame"), dict(mode_id=-1), dict(mode_id=1 << 53),
])
def test_later_literal_error_cannot_hide_behind_a_reference_or_repeat(session, bad):
    script = route(session, **(dict(x="$first.x", y="$first.y") | bad))
    script["steps"][-1] = dict(op="repeat", count=2, steps=[script["steps"][-1]])
    with pytest.raises(ValueError):
        execute_script(session, script)
    assert session.calls == []


@pytest.mark.parametrize("backend", ["wine-qemu", "wine-ne-qemu", "dosbox-qemu", "scummvm-gob"])
def test_other_backends_reject_dos_placement_before_capture(session, backend):
    if session.backend_name == "rust-dos":
        # These backends inherit or delegate only the shared DebugSession implementation.
        session.click_frame = DebugSession.click_frame.__get__(session)
        session.backend_name = backend
    else:
        session.backend_name = None
        session.metadata = {"backend": backend}
    params = dict(x=3, y=4, placement="dosbox", cell_grid=[80, 25])
    with pytest.raises(ValueError):
        session.click_frame(**params)
    with pytest.raises(ValueError):
        execute_script(session, route(session, **params))
    assert session.calls == []
    session.click_frame(3, 4, cell_grid=[80, 25])
    expected_x = 28 if session.meta["width"] == 640 else 31
    assert session.calls[1] == ("grid", 7, [expected_x, 72])
