"""Scripted pointer and keyboard evidence on two small, self-contained VGA programs."""

from hashlib import sha256

from PIL import Image
import pytest

from fdisbull.project import Project
from test_rust_dos_portable_scene import CODE as PRESS
from rust_dos_script_cases import PROFILES, script, script_profile


pytestmark = pytest.mark.parametrize("lane", PROFILES)


# Paint alternating colors while checking BIOS input. DS:0102 holds
# the most recent ASCII byte, DS:0103 counts completed INT 16h reads.
KEYS = bytes.fromhex(
    "eb020000 b81300 cd10 b800a0 8ec0 fc b80202 31ff b9007d f3ab "
    "350606 50 b401 cd16 740b 30e4 cd16 a20201 fe060301 58 ebe1")


def image(project, artifact, digest, dest):
    project.debug_export(artifact, dest)
    assert sha256(dest.read_bytes()).hexdigest() == digest
    with Image.open(dest) as im:
        assert im.format == "PNG"
        return im.convert("RGB")


def launch(tmp_path, filename, data):
    game = tmp_path / "game"
    game.mkdir()
    exe = game / filename
    exe.write_bytes(data)
    return Project.create(tmp_path / "input.fdb", exe, image="com")


def start(d, lane, ms):
    if lane != "dosbox":
        assert d.registers()["native_cpu_mode"] == lane.split("-")[1]
        assert d.status()["capabilities"]["native_extensions"] is lane.startswith("native-")
    assert d.run(guest_ms=ms, timeout_ms=12000)["outcome"] == "guest_time"
    assert d.memory("1000:0102", length=2)["hex"] == "0000"


def test_script_click_frame_binds_preclick_grid_and_real_mouse_press(tmp_path, lane):
    exe, options = script_profile(lane)
    with launch(tmp_path, "PRESS.COM", PRESS) as p, p.debugger(exe, tmp_path / "game", **options) as d:
        start(d, lane, 250)
        # Resolve a logical cell to a native pixel using the actual frame
        # dimensions. No cross-emulator geometry or frame clock equality.
        probe, click = script(
            d, {"op": "frame-probe", "points": [[0, 0], [16, 16]], "as": "picture"},
            {"op": "click-frame", "x": 3, "y": 4, "cell_grid": [16, 10], "grid_step": 16,
             "mode_id": "$picture.mode_id", "button": "left", "hold_ms": 80, "name": "target.png"})
        w, h = probe["width"], probe["height"]
        assert w % 16 == h % 10 == 0
        target = [3 * (w // 16) + w // 32, 4 * (h // 10) + h // 20]
        assert [click["x"], click["y"]] == target
        assert click["frame_phase"] == "before_queued_click" and click["mode_id"] == probe["mode_id"]
        marked = click["frame"]
        grid = marked["metadata"]["coordinate_grid"]
        assert grid["target"] == target and not grid["resized"]
        raw = image(p, grid["source_artifact"], grid["source_sha256"], tmp_path / "source.png")
        label = image(p, marked["artifact"], marked["sha256"], tmp_path / "target.png")
        assert label.size == raw.size == (w, h)
        assert label.getpixel(tuple(target)) == (255, 90, 180)
        assert raw.getpixel(tuple(target)) != label.getpixel(tuple(target))
        for sample in probe["samples"]:
            assert list(raw.getpixel((sample["x"], sample["y"]))) == sample["rgb"]
        assert probe["samples"][0]["rgb"] == [0, 0, 0]
        queued = click["click"]
        if lane == "dosbox":
            assert queued["accepted"] and queued["delivery"] == "queued"
        else:
            assert queued["held"] and not queued["delivered"] and click["frame_id"] == probe["frame_id"]
        # The click acknowledgement comes before the guest reads INT 33h.
        assert d.memory("1000:0102", length=2)["hex"] == "0000"
        assert d.run(guest_ms=250, timeout_ms=12000)["outcome"] == "guest_time"
        after, = script(d, {"op": "frame-probe", "points": [[0, 0], [16, 16]]})
        red, green, blue = after["samples"][0]["rgb"]
        assert (red >> 2, green, blue) == (42, 0, 0)
        assert after["samples"][1]["rgb"] == [0, 0, 0]
        assert d.memory("1000:0102", length=2)["hex"] == "0100"
        assert d.step()["completed"] and d.memory("1000:0102", length=2)["hex"] == "0100"
        if lane != "dosbox":
            assert d.input_result(queued["op"])["delivered"]


def test_script_frame_input_edges_reach_the_application_once(tmp_path, lane):
    exe, options = script_profile(lane)
    with launch(tmp_path, "KEYS.COM", KEYS) as p, p.debugger(exe, tmp_path / "game", **options) as d:
        start(d, lane, 100)
        extra = dict(sampling="render") if lane.startswith("native-") else {}
        down, first, up, rest, pixels = script(
            d, dict(op="frame-inputs", edges=[dict(key="a", pressed=True)]),
            dict(op="frame-advance", frames=1, timeout_ms=15000, **extra),
            dict(op="frame-inputs", edges=[dict(key="a", pressed=False)]),
            dict(op="frame-advance", frames=3, timeout_ms=30000, **extra),
            dict(op="frame-probe", points=[[0, 0], [24, 24]]))
        assert first["completed_frames"] == 1 and rest["completed_frames"] == 3
        frames = first["frames"] + rest["frames"]
        assert all(f["completed"] for f in frames)
        if lane == "dosbox":
            assert down["keyboard"]["frame_keys"] == ["a"] and up["keyboard"]["frame_keys"] == []
            assert down["accepted"] and up["accepted"]
            assert all(f["stop_reason"]["kind"] == "frame" for f in frames)
        else:
            assert down["frame_keys"] == ["a"] and up["frame_keys"] == []
            assert down["held"] and up["held"] and down["op"] != up["op"]
            assert all(d.input_result(edge["op"])["delivered"] for edge in (down, up))
            assert all(f["sampling"] == extra.get("sampling", "guest-ms") for f in frames)
        assert d.memory("1000:0102", length=2)["hex"] == "6101"
        shot = d.screenshot(hooks=False)
        picture = image(p, shot["artifact"], shot["sha256"], tmp_path / "after.png")
        assert picture.size == (pixels["width"], pixels["height"])
        assert len(pixels["samples"]) == 2
        for s in pixels["samples"]:
            assert list(picture.getpixel((s["x"], s["y"]))) == s["rgb"]
        assert d.advance_frames()["completed_frames"] == 1
        assert d.memory("1000:0102", length=2)["hex"] == "6101"
