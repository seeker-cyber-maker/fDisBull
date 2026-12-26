"""Installed script behavior on small authored DOS fixtures, with independent observations."""
from contextlib import contextmanager
from hashlib import sha256

from PIL import Image
import pytest

from fdisbull.project import Project
from test_rust_dos_portable_scene import CODE, _definition
from test_rust_dos_timeline import PAINT
from rust_dos_script_cases import PROFILES, script, script_profile


pytestmark = pytest.mark.parametrize("lane", PROFILES)


@contextmanager
def guest(tmp_path, lane, code):
    exe, options = script_profile(lane)
    game = tmp_path / "game"
    game.mkdir()
    target = game / ("PRESS.COM" if code == CODE else "PAINT.COM")
    target.write_bytes(code)
    with Project.create(tmp_path / "script.fdb", target, image="com") as p:
        with p.debugger(exe, game, **options) as d:
            if lane != "dosbox":
                assert d.registers()["native_cpu_mode"] == lane.split("-")[1]
                assert d.status()["capabilities"]["native_extensions"] is options["native_extensions"]
            yield p, d
    assert target.read_bytes() == code


def png(p, result, path):
    p.debug_export(result["artifact"], path)
    assert sha256(path.read_bytes()).hexdigest() == result["sha256"]
    with Image.open(path) as im:
        assert im.format == "PNG"
        return im.convert("RGB")


def button(d, pressed):
    assert d.memory("1000:0102", length=2)["hex"] == ("0100" if pressed else "0000")
    display = d.frame_probe([[0, 0]])
    red, green, blue = display["samples"][0]["rgb"]
    assert (red >> 2, green, blue) == ((42 if pressed else 0), 0, 0)
    return display


def test_checked_scene_actions_and_raw_click(tmp_path, lane):
    with guest(tmp_path, lane, CODE) as (p, d):
        assert d.run(guest_ms=250, timeout_ms=10000)["outcome"] == "guest_time"
        saved = d.save_state()
        scene = None
        for idx, action in enumerate(("scene-act", "scene-click", "click")):
            if idx:
                d.load_state(saved["artifact"])
                # DOSBox-X needs a completed source frame after a load.
                assert d.run(guest_ms=100, timeout_ms=10000)["outcome"] == "guest_time"
            display = button(d, False)
            # Restore can change mode identity. Refresh one scene revision
            # rather than registering competing buttons on the same pixels.
            scene = p.debug_save_scene("pad", _definition(display, d.screenshot()), parent=scene)["id"]
            target = dict(scene=scene, object="button")
            checked, asserted, waited, clear, blocked = script(
                d, dict(op="scene-check", **target), dict(op="scene-assert", **target),
                dict(op="scene-wait", timeout_ms=5000, **target),
                dict(op="scene-navigation", scene=scene, point=[1, 1]),
                dict(op="scene-navigation", scene=scene, point=[2, 1]))
            assert all(r["status"] == "matched" for r in (checked, asserted, waited))
            assert (clear["classification"], blocked["classification"]) == ("clear", "blocked")
            assert button(d, False)["mode_id"] == display["mode_id"]
            if action == "click":
                clicked, = script(d, dict(op="click", x=8, y=8, button="left", hold_ms=80,
                                          mode_id=display["mode_id"], frame_id=display["frame_id"]))
                if lane == "dosbox":
                    assert clicked["accepted"] and clicked["delivery"] == "queued"
                else:
                    assert clicked["held"] and clicked["queued"] > 0 and not clicked["delivered"]
                assert d.run(guest_ms=250, timeout_ms=10000)["outcome"] == "guest_time"
            else:
                acted, = script(d, dict(op=action, **target, timeout_ms=10000, slice_ms=100))
                assert acted["status"] == "matched" and acted["complete"] and acted["predicate_matched"]
            button(d, True)
            assert int(d.registers()["general"]["eax"], 16) & 0xffff == 0xa000
            # The fixture parks after the store. One more native CPU
            # step must not create an additional application press.
            assert d.step()["completed"]
            assert d.memory("1000:0102", length=2)["hex"] == "0100"


def test_script_screenshot_hooks_capture_state_without_execution(tmp_path, lane):
    with guest(tmp_path, lane, CODE) as (p, d):
        d.run(guest_ms=250, timeout_ms=10000)
        pixels = button(d, False)
        regs = d.registers()["general"]
        policy = dict(pre=[dict(op="memory", address="1000:0102", length=2)], post=[dict(op="registers")])
        configured, image, readback = script(d, dict(op="screenshot-hooks", configuration=policy),
                                             dict(op="screenshot", name="checked.png"), dict(op="screenshot-hooks"))
        assert configured == readback and configured["configured"]
        hooks = image["screenshot_hooks"]
        assert hooks["ok"] and hooks["restore"]["ok"] and hooks["pre"]["ok"] and hooks["post"]["ok"]
        assert hooks["policy_sha256"] == configured["sha256"]
        assert hooks["pre"]["steps"][0]["result"]["hex"] == "0000"
        assert hooks["post"]["steps"][0]["result"]["general"] == regs
        picture = png(p, image, tmp_path / "checked.png")
        assert picture.size == (pixels["width"], pixels["height"])
        assert list(picture.getpixel((0, 0))) == pixels["samples"][0]["rgb"]
        assert d.registers()["general"] == regs
        button(d, False)


def test_script_frames_cache_pin_and_restore(tmp_path, lane):
    with guest(tmp_path, lane, PAINT) as (p, d):
        native = lane.startswith("native-")
        options = dict(sampling="render") if native else {}
        warm, start, status, move, image, pin = script(
            d, dict(op="frame-advance", frames=3, timeout_ms=25000, **options),
            dict(op="timeline-start", max_frames=3), dict(op="timeline-status"),
            dict(op="timeline-advance", timeout_ms=15000, **options),
            dict(op="timeline-image", name="frame.png"), dict(op="timeline-pin", name="frame.sav"))
        assert warm["completed_frames"] == 3 and all(row["completed"] for row in warm["frames"])
        assert status["active"] and status["valid"] and status["point"] == start["point"]
        assert status["available_back"] == 0 and move["completed_frames"] == 1
        row, = move["frames"]
        frame = row["native_frame"]
        assert frame["completed"] and frame["frame_id"] == image["metadata"]["frame_id"]
        assert image["metadata"]["point"] == row["point"] != start["point"]
        assert pin["sha256"] == row["checkpoint_sha256"] == image["metadata"]["checkpoint_sha256"]
        p.debug_export(pin["artifact"], tmp_path / "frame.sav")
        assert sha256((tmp_path / "frame.sav").read_bytes()).hexdigest() == pin["sha256"]
        rgb = png(p, image, tmp_path / "frame.png")
        view = d.frame_probe([[0, 0], [32, 32]])
        assert rgb.size == (view["width"], view["height"])
        assert [list(rgb.getpixel((x, y))) for x, y in ((0, 0), (32, 32))] == [s["rgb"] for s in view["samples"]]
        if lane == "dosbox":
            assert frame["stop_reason"]["kind"] == "frame"
        else:
            assert frame["sampling"] == ("render" if native else "guest-ms")
            assert sha256(rgb.tobytes()).hexdigest() == frame["frame_sha256"]
            if native:
                assert frame["completed_render"]["sha256"] == frame["frame_sha256"]
            else:
                assert frame["frames_drawn"] == frame["frames_drawn_before"] + 1
        regs = d.registers()
        ram = d.memory("1000:0102", length=1)["hex"]
        future, rewind, old, recovered = script(
            d, dict(op="timeline-advance", timeout_ms=15000, **options),
            dict(op="timeline-rewind", frames=1), dict(op="timeline-image", name="restored.png"),
            dict(op="timeline-status"))
        assert future["frames"][0]["point"] != row["point"]
        assert rewind["full_native_state_loaded"] and rewind["full_machine_restored"]
        assert old["sha256"] == image["sha256"] and recovered["point"] == row["point"]
        assert recovered["checkpoint_sha256"] == pin["sha256"]
        restored = d.registers()
        for key in ("general", "instruction_pointer"):
            assert restored[key] == regs[key]
        assert d.memory("1000:0102", length=1)["hex"] == ram
        stop, released = script(d, dict(op="timeline-stop"), dict(op="timeline-status"))
        assert stop["stopped"] and stop["released_bytes"] > 0 and not stop["target_executed"]
        assert not released["active"] and not released["retained_points"]
