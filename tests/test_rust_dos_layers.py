"""Compare native stopped CPU and RAM observations with the original module."""
import os

import pytest

from fdisbull.desqview import write_probe
from fdisbull.project import Project
from fdisbull.rust_dos_probe import RustDOSProbeError
from fdisbull.screenshot_hooks import ScreenshotHookError
from test_screenshot_hooks import color, policy

pytestmark = pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")


def machine(tmp_path, code):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "LOOP.COM"
    binary.write_bytes(bytes.fromhex(code))
    project = Project.create(tmp_path / "test.fdb", binary, image="com")
    project.analyze(max_instructions=24)
    return project


def start(project, tmp_path, deterministic=True):
    return project.debugger(os.environ["RUST_DOS_BIN"], tmp_path / "game",
                            backend="rust-dos", deterministic=deterministic)


@pytest.mark.parametrize("deterministic", [True, False])
def test_stacked_layers_state_and_conflict(tmp_path, deterministic):
    original = "b811118b1e0101ebfe"
    with machine(tmp_path, original) as p, start(p, tmp_path, deterministic) as d:
        assert d.context(d.contexts()["selected"]) is d
        with pytest.raises(ValueError):
            d.context("machine")
        base = d.save_state()
        first = d.layer_patch("first", "1000:0101", expected_hex="1111", data_hex="2222")["layer"]
        second = d.layer_patch("second", "1000:0101", expected_hex="1111", data_hex="3333")["layer"]
        assert d.code("1000:0100", length=3)["instructions"][0]["bytes"] == "b83333"
        snapshot = d.capture_code("1000:0100", length=3)
        assert snapshot["metadata"]["active_layers"] == [first, second]
        with pytest.raises(RustDOSProbeError, match="bytes differ"):
            d.breakpoint("1000:0100")
        bp = d.breakpoint("1000:0100", view="execute")
        assert bp["bytes_verified"] and not bp["static_bytes_verified"]
        assert bp["runtime_bytes"] == "b83333"
        d.delete_breakpoint(bp)
        checkpoint = d.save_state()
        d.step(2)
        assert d.registers()["ax"] == d.registers()["bx"] == "3333"
        assert int(d.registers()["general"]["eax"], 16) == 0x3333
        d.load_state(base["artifact"])
        assert d.layers()["active"] == []
        assert d.memory("1000:0100", length=9)["hex"] == original
        d.load_state(checkpoint["artifact"])
        assert d.layers()["active"] == [first, second]
        d.layer_enable(second, enabled=False)
        assert d.memory("1000:0101", length=2)["hex"] == "2222"
        d.write_memory("1000:0101", "44", expected_hex="22")
        with pytest.raises(ValueError, match="conflict"):
            d.layers([])
        clear = d.layers([], conflict="keep_changed")
        assert len(clear["preserved_changed_bytes"]) == 1
        assert d.memory("1000:0101", length=2)["hex"] == "4411"
    assert (tmp_path / "game/LOOP.COM").read_bytes() == bytes.fromhex(original)


def test_hook_redirect_and_budget(tmp_path):
    with machine(tmp_path, "40 43 41 b82a4c cd21") as p, start(p, tmp_path) as d:
        d.hook("1000:0101", actions=[
            {"op": "registers", "registers": {"ebx": {"expected": 0, "value": 33}}},
            {"op": "redirect", "address": "1000:0103"}])
        result = d.run(guest_ms=70, timeout_ms=4000)
        assert result["outcome"] == "guest_exit"
        assert result["status"]["stop"]["exit"]["code"] == 42
        assert result["requested_guest_ms"] == 70
        hit, = result["hook_hits"]
        assert [a["op"] for a in hit["actions"]] == ["registers", "redirect"]
        assert not d.hooks()["hooks"]


def test_changed_value_watch_hook(tmp_path):
    with machine(tmp_path, "c606070107 ebfe 00") as p, start(p, tmp_path) as d:
        hook = d.hook("1000:0107", access="w", actions=[{"op": "registers", "registers": {
            "eax": {"expected": 0, "value": 99}}}])
        result = d.run(guest_ms=30, stop_on_hook=True)
        assert result["outcome"] == "hook", result["status"]["stop"].get("watch")
        assert result["hook_hits"][0]["hook"] == hook["hook"]
        assert int(d.registers()["eax"], 16) == 99
        assert not d.controls()["hooks"]


def test_screenshot_policy_actual_draw_and_restore(tmp_path):
    with machine(tmp_path, "b81300cd10b800a08ec0b00426a20000ebf8") as p, start(p, tmp_path) as d:
        hide = d.layer_patch("hide", "1000:010b", expected_hex="04", data_hex="00")["layer"]
        d.run(guest_ms=80)
        assert color(p, d.screenshot(hooks=False)) == (0, 0, 0)
        d.screenshot_hooks(policy(hide))
        image = d.screenshot()
        r, g, b = color(p, image)
        assert r > 100 and g == b == 0
        assert image["screenshot_hooks"]["restore"] == dict(ok=True, active=[hide])
        assert image["metadata"]["screenshot_hooks"]["capture_layers"] == []
        d.screenshot_hooks(dict(suspend_layers=[hide]))
        with pytest.raises(ScreenshotHookError) as error:
            d.screenshot()
        assert error.value.result["restore"]["ok"]
        assert d.layers()["active"] == [hide]


def test_desqview_absence_helper(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "FDVAPI.COM"
    helper = write_probe(binary, mode="breakpoint", yields=3, nonce="ab" * 16)
    with Project.create(tmp_path / "helper.fdb", binary, image="com") as p, start(p, tmp_path) as d:
        p.analyze(max_instructions=512)
        d.breakpoint(f"1000:{helper['report']['ready_com_offset']:04x}")
        assert d.run(guest_ms=500)["outcome"] == "breakpoint"
        base = d.runtime_load * 16
        result = d.desqview_observe(base + helper["report"]["com_offset"], probe_base=base, expected_nonce="ab" * 16)
        assert result["helper"]["verified_at_ready_stop"]
        assert result["parsed"]["status"] == "absent"
