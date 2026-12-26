"""Discover, navigate, act and verify the same authored scene on both debuggers."""
import os

import pytest

from fdisbull.project import Project

# Record the number of left presses returned by the DOS mouse driver at
# 0102h, paint a red pixel at (0,0), then wait in a loop.
CODE = bytes.fromhex(
    "eb02 0000 b81300 cd10 31c0 cd33 31db b80500 cd33 85db 74f5 "
    "891e0201 b800a0 8ec0 26c606000004 ebfe")
REFERENCE = os.environ.get("FDISBULL_DOSBOX")
STOCK = os.environ.get("RUST_DOS_BIN")
NATIVE = os.environ.get("FDISBULL_NATIVE_RUST_DOS_BIN")


def _definition(display, image):
    def pixel(red):
        return dict(pixels=dict(samples=[dict(x=0, y=0, rgb=[red, 0, 0])], tolerance=8))

    empty = pixel(0)
    context = dict(state="waiting for one click", triggers=["mouse reset"])
    nav = dict(space="pad-cells", width=8, height=8,
               actor=dict(width=2, height=2, anchor=[0, 1]),
               walkable=dict(rect=[0, 0, 8, 8]),
               colliders=[dict(id="wall", area=dict(rect=[3, 0, 4, 8]), when=dict(constant=True))],
               provenance=dict(extraction_rule="manual", source_facts=["test grid"], evidence_status="authored"))
    obj = dict(name="button", context=context, area=dict(rect=[4, 4, 16, 16]), point=[8, 8],
               visible=empty, ready=empty, enabled=empty, action=dict(kind="click"),
               outcome=dict(all=[pixel(170), dict(memory=dict(address="1000:0102", length=2, hex="0100"))]))
    return dict(format="fdisbull-scene-1", width=display["width"], height=display["height"],
                mode_id=image["metadata"]["mode_id"], reference=image["artifact"],
                context=context, match=empty, navigation=nav, objects=[obj])


def _play(project, d, lane):
    d.run(guest_ms=250, timeout_ms=10000)
    frame = d.frame_probe([[0, 0]])
    assert (frame["width"], frame["height"]) in ((320, 200), (640, 400))
    assert frame["samples"][0]["rgb"] == [0, 0, 0]
    scene = project.debug_save_scene("pad-" + lane, _definition(frame, d.screenshot()))["id"]
    assert d.scene_check(scene, object="button")["status"] == "matched"
    assert d.scene_wait(scene, object="button", timeout_ms=5000)["status"] == "matched"
    assert d.scene_navigation(scene, [1, 1])["classification"] == "clear"
    assert d.scene_navigation(scene, [2, 1])["classification"] == "blocked"
    saved = d.save_state()
    result = d.scene_act(scene, "button", slice_ms=100, timeout_ms=10000)
    assert result["status"] == "matched"
    check = d.wait({"count": dict(kind="memory", address="1000:0102", length=2)},
                   dict(observation="count", equals="0100"), guest_ms=500, timeout_ms=5000)
    assert check["matched"] and check["last_observation"] == {"count": "0100"}
    red, green, blue = d.frame_probe([[0, 0]])["samples"][0]["rgb"]
    assert (red >> 2, green, blue) == (42, 0, 0)
    if lane != "dosbox":
        ax = int(d.registers()["general"]["eax"], 16) & 0xffff
        assert ax == 0xa000
        edit = d.write_registers({"ax": {"expected": ax, "value": 0x5a5a}})
        assert edit["assistance"] == "diagnostic register edit"
        assert int(d.registers()["general"]["eax"], 16) & 0xffff == 0x5a5a
    d.load_state(saved["artifact"])
    assert d.memory("1000:0102", length=2)["hex"] == "0000"
    return check["last_observation"], red >> 2


@pytest.mark.skipif(not REFERENCE, reason="requires FDISBULL_DOSBOX")
@pytest.mark.parametrize("native", [False, True])
def test_scene_action_and_navigation_preserve_application_observations(tmp_path, native):
    exe = NATIVE if native else STOCK
    if not exe:
        pytest.skip("requires FDISBULL_NATIVE_RUST_DOS_BIN" if native else "requires RUST_DOS_BIN")
    game = tmp_path / "game"
    game.mkdir()
    path = game / "PRESS.COM"
    path.write_bytes(CODE)
    with Project.create(tmp_path / "pad.fdb", path, image="com") as project:
        with project.debugger(REFERENCE, game, backend="dosbox") as ref:
            expected = _play(project, ref, "dosbox")
        for real in (True, False):
            with project.debugger(exe, game, backend="rust-dos", deterministic=True,
                                  real_mode=real, native_extensions=native) as d:
                assert _play(project, d, "real" if real else "v86") == expected
    assert path.read_bytes() == CODE
