"""Timeline PNGs from the first changed stop and the input-drained stop."""

import hashlib
import os

from PIL import Image
import pytest

from fdisbull.debug_script import validate_script
from fdisbull.project import Project
from test_rust_dos_timeline import PAINT, TAP, painter as painter


def _check_png(d, result, path, expected):
    d.project.debug_export(result["artifact"], path)
    with Image.open(path) as image:
        assert image.mode == "RGB"
        assert hashlib.sha256(image.tobytes()).hexdigest() == expected
    assert result["metadata"]["frame_sha256"] == expected
    assert result["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize("storage,sampling", [("full", "guest-ms"), ("delta", "step")])
def test_timeline_exports_both_stops_after_rewind(painter, tmp_path, storage, sampling):
    d = painter
    d.timeline_start(storage_mode=storage, max_frames=2)
    result = d.timeline_advance(inputs=[{"frame": 0, "edges": TAP}], sampling=sampling, timeout_ms=20000)
    record = result["frames"][0]
    frame = record["native_frame"]
    first = frame["first_observed"]
    assert first["input_queue"] > 0 and first["guest_ns"] < frame["guest_stop_ns"]
    assert first["frame_sha256"] != frame["frame_sha256"]
    assert d.project.debug_artifacts(run=d.run_id)["artifacts"] == []
    assert first["image_retained"] and "_first_capture" not in frame
    future = d.timeline_advance()["timeline"]
    assert d.timeline_rewind()["restored"]["display_verified"]
    status = d.status()
    early = d.timeline_image(observation="first_observed")
    final = d.timeline_image()
    _check_png(d, early, tmp_path / "early.png", first["frame_sha256"])
    _check_png(d, final, tmp_path / "final.png", frame["frame_sha256"])
    assert d.status()["state_seq"] == status["state_seq"]
    assert d.frame_probe([])["frame_sha256"] == frame["frame_sha256"]
    assert final["metadata"]["current_machine"]
    meta = early["metadata"]
    assert meta["historical_reference"] and not meta["current_machine"]
    assert meta["observation"] == "first_observed" and not meta["exact_renderer_boundary"]
    assert meta["point"] == record["point"] and meta["checkpoint_sha256"] == record["checkpoint_sha256"]
    for key in ("inputs", "input_queue", "guest_ns", "op", "cs_ip", "state_revision", "stop_seq", "frame_id"):
        assert meta[key] == first[key]

    # Fork from the restored checkpoint, evict the initial point, and
    # check the retained successor even when its delta base was promoted.
    branch = d.timeline_advance(2)["timeline"]
    assert branch["branch"] != future["branch"]
    assert future["point"] not in {row["point"] for row in branch["points"]}
    row = branch["points"][0]
    assert row["point"] == record["point"] and row["storage_kind"] == "full"
    assert row["first_image_retained"] and row["additional_image_size"] == early["size"]
    assert sum(p["image_bytes"] for p in branch["points"]) == branch["image_bytes_used"]
    assert sum(p["image_size"] + p["additional_image_size"] for p in branch["points"]) == branch["image_payload_bytes"]
    assert branch["bytes_used"] == sum(branch[k] for k in ("image_bytes_used", "state_bytes_used", "input_bytes_used"))
    d.timeline_rewind(2)
    assert d.timeline_image(observation="first_observed")["sha256"] == early["sha256"]


@pytest.mark.parametrize("invalid", [None, "first", "latest", {}, True])
def test_invalid_image_observation_rejects_script_before_execution(invalid):
    with pytest.raises(ValueError, match="observation"):
        validate_script({"format": "fdisbull-script-1", "backend": "rust-dos", "steps": [
            {"op": "step"}, {"op": "timeline-image", "observation": invalid},
        ]})


def test_first_image_script_shares_checkpoint_png_without_input_and_honors_dirty_state(painter):
    d = painter
    d.timeline_start()
    with pytest.raises(ValueError, match="initial timeline point"):
        d.timeline_image(observation="first_observed")
    result = d.script({"format": "fdisbull-script-1", "backend": "rust-dos", "steps": [
        {"op": "timeline-advance"},
        {"op": "timeline-image", "observation": "first_observed"},
        {"op": "timeline-image", "observation": "checkpoint"},
    ]})
    assert result["ok"], result["error"]
    advance, early, final = [row["result"] for row in result["steps"]]
    point = advance["timeline"]["points"][-1]
    assert point["first_image_retained"] and point["additional_image_size"] == 0
    assert early["sha256"] == final["sha256"] == point["image_sha256"]
    assert early["metadata"]["current_machine"] and early["metadata"]["checkpoint_stop"]
    assert "first_observed" not in final["metadata"]
    d.frame_inputs(TAP)
    dirty = d.timeline_image(observation="first_observed")
    assert dirty["metadata"]["historical_reference"] and not dirty["metadata"]["current_machine"]
    assert d.timeline_status()["current_dirty"]


def _offline_capture(*, image_limit=10000, same_pixels=False):
    from fdisbull.rust_dos_timeline import RustDOSTimelineMixin

    d = RustDOSTimelineMixin()
    history = dict(id="timeline", cursor=0, points=[], current_dirty=False, manifest="disk",
                   max_state_bytes=128, max_image_bytes=image_limit, storage_mode="full",
                   next_frame=1, captures_used=0)
    d._timeline_require = lambda: history
    d._disk_manifest = lambda: "disk"
    d._timeline_checkpoint = lambda _: dict(data=b"s", sha256=hashlib.sha256(b"s").hexdigest(),
                                             metadata=dict(disk_manifest="disk"))
    d._artifact = lambda name, kind, data, metadata: (data, metadata)
    early, late = b"abc", b"abc" if same_pixels else b"xyz"
    first = dict(width=1, height=1, frame_sha256=hashlib.sha256(early).hexdigest(), frame_id=1)
    last = dict(width=1, height=1, frame_sha256=hashlib.sha256(late).hexdigest(), frame_id=2)
    d._frame = lambda: (last, late)
    boundary = dict(last, samples=2, draw_observation=dict(sample=1),
                    first_observed=dict(first, guest_ns=10), _first_capture=(first, early))
    point = d._timeline_capture(history, boundary=boundary)
    history["points"].append(point)
    return d, point, boundary


def test_first_stop_is_historical_even_with_identical_pixels():
    d, point, boundary = _offline_capture(same_pixels=True)
    assert "first_image" not in point
    data, metadata = d.timeline_image(observation="first_observed")
    assert data == point["image"]
    assert metadata["historical_reference"] and not metadata["checkpoint_stop"]
    assert metadata["frame_id"] != boundary["frame_id"]


def test_first_stop_respects_image_budget_without_losing_the_checkpoint():
    from fdisbull.debug_timeline import _encoded

    _, point, _ = _offline_capture()
    combined = len(point["image"]) + len(_encoded(point["image_metadata"]))
    combined += len(point["first_image"]) + len(_encoded(point["first_metadata"]))
    d, point, receipt = _offline_capture(image_limit=combined - 1)
    assert not receipt["first_observed"]["image_retained"]
    assert "first_image" not in point and "first_metadata" not in point
    with pytest.raises(ValueError, match="max_image_bytes"):
        d.timeline_image(observation="first_observed")
    assert d.timeline_image()[0] == point["image"]
    _, retained, receipt = _offline_capture(image_limit=combined)
    assert receipt["first_observed"]["image_retained"]
    assert retained["bytes"] - point["bytes"] == len(retained["first_image"]) + len(_encoded(retained["first_metadata"]))


@pytest.mark.parametrize("tamper", ["png", "remove", "clock"])
def test_timeline_rejects_changed_first_capture(tamper):
    d, point, _ = _offline_capture()
    if tamper == "png":
        point["first_image"] = point["image"]
    elif tamper == "remove":
        del point["first_image"]
    else:
        point["first_metadata"]["guest_ns"] += 1
    with pytest.raises(ValueError, match="envelope hash"):
        d.timeline_image(observation="first_observed")
    with pytest.raises(ValueError, match="envelope hash"):
        d.timeline_image()


@pytest.mark.skipif(not (os.environ.get("FDISBULL_FRAME_DOSBOX") and os.environ.get("RUST_DOS_BIN")),
                    reason="requires both prepared DOSBox-X and Rust-DOS")
def test_same_painter_exports_checkpoint_images_across_backends_and_restart(tmp_path):
    # Compare the common workflow. The two backends count different units.
    game = tmp_path / "game"
    game.mkdir()
    target = game / "PAINT.COM"
    target.write_bytes(PAINT)
    database = tmp_path / "paired.fdb"
    images = []
    with Project.create(database, target, image="com") as project:
        for executable, options in [(os.environ["FDISBULL_FRAME_DOSBOX"], {}),
                                    (os.environ["RUST_DOS_BIN"], dict(backend="rust-dos", deterministic=True))]:
            with project.debugger(executable, game, **options) as d:
                d.advance_frames(3)
                d.timeline_start(max_frames=2)
                row = d.timeline_advance()["frames"][0]
                original = d.timeline_image()
                d.timeline_advance()
                restored = d.timeline_rewind()
                assert restored["timeline"]["point"] == row["point"]
                check = d.timeline_image()
                assert check["sha256"] == original["sha256"]
                assert check["metadata"]["checkpoint_sha256"] == row["checkpoint_sha256"]
                images.append(check)
                if options:
                    first = d.timeline_image(observation="first_observed")
                    assert first["sha256"] == original["sha256"]
                    assert not first["metadata"]["exact_renderer_boundary"]
                    images.append(first)
    with Project(database) as reopened:
        for result in images:
            output = tmp_path / (result["artifact"] + ".png")
            reopened.debug_export(result["artifact"], output)
            assert hashlib.sha256(output.read_bytes()).hexdigest() == result["sha256"]
            with Image.open(output) as image:
                image.verify()
