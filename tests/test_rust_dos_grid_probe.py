"""Sample the same known display cells without discarding native RGB or frame identity."""
from types import SimpleNamespace

import pytest

from fdisbull.debug_script import validate_script
from fdisbull.rust_dos_video import RustDOSVideoMixin
from fdisbull.scenes import SceneSessionMixin


class Reference(SceneSessionMixin):
    rpc = SimpleNamespace(capabilities={"video": {"pixel_probe": True}})

    def __init__(self, **change):
        self.calls = []
        self.events = []
        self.change = change

    def call(self, method, params):
        assert method == "video.probe"
        points = params["points"]
        self.calls.append(points)
        result = dict(format="rgb-samples", width=320, height=200, session_id="ses-1",
                      frame_id=12, mode_id=6, state_revision=10, samples=[
                          dict(x=x, y=y, rgb=[85, 255, 85]) for x, y in points])
        if len(self.calls) > 1:
            result.update(self.change)
        return result

    def _event(self, kind, result):
        self.events.append((kind, result))


class Rust(RustDOSVideoMixin):
    def __init__(self):
        self.calls = []
        self.events = []

    def _frame(self):
        self.calls.append("frame")
        frame = bytearray(640 * 400 * 3)
        for x, y in [(1, 1), (639, 399)]:
            offset = (y * 640 + x) * 3
            frame[offset:offset + 3] = bytes([84, 252, 84])
        return dict(width=640, height=400, frame_id=87, frame_sha256="a" * 64), bytes(frame)

    def _event(self, kind, result):
        self.events.append((kind, result))


def test_same_cells_preserve_physical_samples_and_derive_six_high_bits():
    points = [[319, 199], [0, 0], [319, 199]]
    reference, rust = Reference(), Rust()
    for session, raw, physical in [
        (reference, [85, 255, 85], points),
        (rust, [84, 252, 84], [[639, 399], [1, 1], [639, 399]]),
    ]:
        result = session.frame_probe(points, cell_grid=[320, 200])
        assert result["cell_grid"] == [320, 200]
        assert result["samples"] == [
            dict(x=x, y=y, cell=point, rgb=raw, rgb6=[21, 63, 21])
            for (x, y), point in zip(physical, points, strict=True)]
        assert session.events == [("frame-probe", result)]
    assert reference.calls == [[], points]
    assert rust.calls == ["frame"]
    assert rust.events[0][1]["frame_sha256"] == "a" * 64
    for session in [Reference(), Rust()]:
        native = session.frame_probe([[1, 1]])
        assert "cell_grid" not in native and set(native["samples"][0]) == {"x", "y", "rgb"}
        assert len(session.calls) == 1


@pytest.mark.parametrize("changed", [
    {"frame_id": 13}, {"mode_id": 7}, {"state_revision": 11}, {"session_id": "ses-2"},
    {"width": 640}, {"height": 400}, {"frame_id": True}, {"frame_id": None},
])
def test_reference_rejects_rebound_geometry(changed):
    session = Reference(**changed)
    with pytest.raises(ValueError, match="frame"):
        session.frame_probe([[1, 2]], cell_grid=[80, 25])
    assert not session.events


@pytest.mark.parametrize(("grid", "points"), [
    ([], []), ([80, 0], []), ([True, 25], [[0, 0]]),
    ([80, 25], [[80, 0]]), ([80, 25], [[0, -1]]), ([80, 25], [[0, False]]),
    ([80, 25], [[1]]), ([80, 25], [[0, 0]] * 4097),
])
def test_invalid_logical_point_refused_before_running_any_step(grid, points):
    for session in [Reference(), Rust()]:
        with pytest.raises(ValueError):
            session.frame_probe(points, cell_grid=grid)
        assert not session.events and not session.calls
    with pytest.raises(ValueError):
        validate_script({"format": "fdisbull-script-1", "steps": [
            {"op": "run", "guest_ms": 20},
            {"op": "frame-probe", "points": points, "cell_grid": grid},
        ]})


def test_empty_observations_still_check_geometry_without_fetching_twice():
    for session in [Reference(), Rust()]:
        with pytest.raises(ValueError, match="whole cells"):
            session.frame_probe([], cell_grid=[79, 25])
        assert not session.events and len(session.calls) == 1
        result = session.frame_probe([], cell_grid=[80, 25])
        assert result["samples"] == [] and result["cell_grid"] == [80, 25]
        assert len(session.calls) == 2


def test_dosbox_grid_needs_a_known_identity_before_sending_pixels():
    session = Reference()
    probe = session.call

    def missing(method, params):
        return dict(probe(method, params), state_revision=None)

    session.call = missing
    with pytest.raises(ValueError, match="frame identity"):
        session.frame_probe([[1, 2]], cell_grid=[80, 25])
    assert session.calls == [[]] and not session.events


@pytest.mark.parametrize("backend", [None, "rust-dos"])
def test_saved_probe_accepts_late_bound_points(backend):
    script = {"format": "fdisbull-script-1", "steps": [
        {"op": "frame-probe", "cell_grid": [80, 25], "points": "$locations"},
        {"op": "frame-probe", "cell_grid": [80, 25], "points": [["$x", 3], "$position"]},
    ]}
    if backend:
        script["backend"] = backend
    validate_script(script)


def test_grid_bounds_accept_the_full_probe_budget_and_preserve_order():
    points = [[i % 320, i // 320] for i in range(4096)]
    for session in [Reference(), Rust()]:
        observed = session.frame_probe(points, cell_grid=[320, 200])
        assert [s["cell"] for s in observed["samples"]] == points
