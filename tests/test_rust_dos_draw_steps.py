"""Observe a counted draw between two consecutive stopped CPU states."""

import os
from unittest.mock import Mock

import pytest

from fdisbull.debug_script import validate_script
from fdisbull.project import Project
from fdisbull.rust_dos_backend import RustDOSSession
from fdisbull.rust_dos_boundary import _registers
from fdisbull.rust_dos_probe import RustDOSProbeError
from test_rust_dos_timeline import TAP, painter as painter


LIVE = pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires stock Rust-DOS")
# Alternating VGA fills. A retrace can arrive partway through REP STOSW.
PAINT = bytes.fromhex("b81300 cd10 b800a0 8ec0 fc b80404 31ff b9007d f3ab 350505 fb f4 ebf2")
# Keep the addresses and alternating fills, but use two NOPs in place
# of STI and HLT so this control can draw throughout the first tick.
BUSY_PAINT = PAINT[:-4] + bytes.fromhex("9090 ebf2")


def _bracket(frame):
    assert frame["sampling"] == "step" and frame["completed"]
    assert frame["exact_renderer_boundary"] is False
    pair = frame["draw_observation"]
    before, after = pair["previous_stop"], pair["first_stop"]
    assert pair["adjacent_native_steps"] and pair["instruction_completed"] is None
    assert before["icount"] + 1 == after["icount"] == frame["first_observed"]["icount"]
    assert before["draws"] + 1 == after["draws"] == frame["frames_drawn"]
    assert before["guest_ns"] == pair["last_unchanged_ns"]
    assert after["guest_ns"] == pair["first_changed_ns"] == frame["first_observed"]["guest_ns"]
    assert after["state_seq"] == frame["first_observed"]["state_revision"]
    assert after["stop_seq"] == frame["first_observed"]["stop_seq"]
    return before, after


@LIVE
@pytest.mark.parametrize("real_mode", [False, True])
def test_draw_step_and_continuous_guest_agree_at_later_boundary(tmp_path, real_mode):
    # A halted painter can wait until IRQ0 at about 55 ms. Keep the
    # 40 ms comparison on both loops, then sample through the wake on
    # the original program. Each pair starts in two fresh processes.
    _compare_paint(tmp_path / "before", real_mode, PAINT, frames=1, target_ms=40)
    _compare_paint(tmp_path / "busy", real_mode, BUSY_PAINT, frames=3, target_ms=40)
    _compare_paint(tmp_path / "after", real_mode, PAINT, frames=3, target_ms=80)


def _compare_paint(tmp_path, real_mode, program, *, frames, target_ms):
    game = tmp_path / "guest"
    game.mkdir(parents=True)
    binary = game / "PAINT.COM"
    binary.write_bytes(program)
    with Project.create(tmp_path / "display.fdb", binary, image="com") as p:
        endpoints = []
        for sample in (False, True):
            with p.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos",
                            deterministic=True, real_mode=real_mode) as d:
                if sample:
                    result = d.advance_frames(frames, sampling="step", max_steps=64, timeout_ms=30000)
                    assert result["completed_frames"] == len(result["frames"]) == frames
                    pairs = [_bracket(f) for f in result["frames"]]
                    assert result["frames"][-1]["frame_sha256"] == d.frame_probe([])["frame_sha256"]
                    fills = [(a, b) for a, b in pairs if a["cs_ip"] == b["cs_ip"] and a["cs_ip"].endswith(":0113")]
                    if frames == 3:
                        assert fills
                    for before, after in fills:
                        left, right = before["registers"], after["registers"]
                        count = left["ecx"] - right["ecx"]
                        assert count > 0 and right["edi"] - left["edi"] == 2 * count
                now = d.status()["activity"]["emulated_ns"] // 1000000
                assert now < target_ms
                stop = d.run(guest_ms=target_ms - now)
                assert stop["outcome"] == "guest_time" and stop["until_ms"] == target_ms
                status = stop["status"]
                endpoints.append((status["cs_ip"], status["icount"], status["activity"]["emulated_ns"],
                                  status["activity"]["frames_drawn"], _registers(d.probe.registers()),
                                  d.frame_probe([])["frame_sha256"]))
        assert endpoints[0] == endpoints[1]


def test_step_budget_leaves_the_last_safe_pause_and_restores_default_sampling(painter):
    d = painter
    before = d.status()
    with pytest.raises(RustDOSProbeError, match="No single draw") as failure:
        d.advance_frames(sampling="step", max_steps=1)
    assert not failure.value.result["completed"]
    assert d.status()["paused"] and d.status()["icount"] == before["icount"] + 1
    assert d.advance_frames()["frames"][0]["sampling"] == "guest-ms"


def test_stepped_timeline_can_restore_and_recapture_the_first_rgb(painter):
    d = painter
    d.timeline_start(max_frames=3)

    def capture():
        frame = d.timeline_advance(sampling="step", max_steps=128, timeout_ms=15000)["frames"][0]["native_frame"]
        before, after = _bracket(frame)
        return (before["icount"], after["registers"], after["guest_ns"], frame["frame_sha256"])

    first = capture()
    d.timeline_rewind()
    assert capture() == first


def test_stepped_draw_honors_an_intervening_breakpoint(painter):
    d = painter
    bp = d.breakpoint({"space": "segmented", "segment": d.registers()["cs"], "offset": "0111"})
    d.timeline_start()
    with pytest.raises(RustDOSProbeError, match="interrupted by breakpoint") as failure:
        d.timeline_advance(sampling="step", max_steps=128)
    assert not failure.value.result["completed"] and not d.closed
    assert not d.timeline_status()["valid"]
    assert d.status()["stop"]["breakpoint"] == bp["breakpoint_id"]


def test_step_sampled_script_records_one_tap_and_checks_guest_memory(painter):
    result = painter.script({"format": "fdisbull-script-1", "backend": "rust-dos", "steps": [
        {"op": "timeline-start", "max_captures": 5},
        {"op": "timeline-advance", "frames": 4, "sampling": "step", "timeout_ms": 30000,
         "inputs": [{"frame": 0, "edges": TAP}]},
        {"op": "memory", "address": "1000:0102", "length": 1, "as": "key"},
        {"op": "assert", "value": "$key.hex", "equals": "61"},
    ]}, timeout_ms=40000)
    assert result["ok"], result["error"]
    frames = [r["native_frame"] for r in result["steps"][1]["result"]["frames"]]
    for frame in frames:
        _bracket(frame)
    receipts = [r for frame in frames for r in frame["inputs"]]
    assert len({r["op"] for r in receipts}) == 1 and receipts[-1]["delivered"]
    assert not receipts[0]["delivered"] and not receipts[0]["follow_up"]
    assert all(r["follow_up"] for r in receipts[1:])
    assert receipts[-1]["delivered_ns"] <= frames[-1]["guest_stop_ns"]


@pytest.mark.parametrize("opts", [dict(sampling="step", max_steps=v) for v in (0, True, 4097, 2.0, "3")]
                         + [dict(sampling="guess"), dict(max_steps=5)])
def test_frame_sampling_options_fail_script_preflight(opts):
    for op in ["frame-advance", "timeline-advance"]:
        with pytest.raises(ValueError):
            validate_script({"format": "fdisbull-script-1", "backend": "rust-dos",
                             "steps": [{"op": "step"}, dict(op=op, **opts)]})


def test_draw_step_rejects_stale_operation_before_accepting_a_frame():
    d = object.__new__(RustDOSSession)
    d.probe = Mock()
    reply = dict(paused=True, reason="step", op=7, icount=4, state_seq=15, stop_seq=15, cs_ip="1000:0100")
    d.probe.step.return_value = reply
    d._raw_status = Mock(return_value=dict(reply, stop=dict(reason="step", op=8)))
    with pytest.raises(RustDOSProbeError, match="Unconfirmed"):
        d._draw_step(dict(state_seq=13), 1000)
    d.probe.step.assert_called_once_with(1, timeout=1, if_state_seq=13)
    d.probe.registers.assert_not_called()


def test_draw_step_rejects_register_drift():
    d = object.__new__(RustDOSSession)
    d.probe = Mock()
    regs = dict.fromkeys(("cs", "ds", "es", "ss", "fs", "gs"), "1000")
    regs.update(dict.fromkeys(("eax", "ebx", "ecx", "edx", "esi", "edi", "ebp", "esp", "eflags"), "00000000"))
    regs["eip"] = "00000100"
    reply = dict(paused=True, reason="step", op=7, icount=4, state_seq=15, stop_seq=15, cs_ip="1000:0100")
    d.probe.step.return_value = dict(reply, registers=regs)
    d._raw_status = Mock(return_value=dict(reply, stop=dict(reason="step", op=7), cpu_mode="real",
                                          activity=dict(frames_drawn=1, emulated_ns=10)))
    d.probe.registers.return_value = dict(regs, state_seq=15, stop_seq=15, system=dict(mode="real"),
                                         edi="00000123")
    with pytest.raises(RustDOSProbeError, match="registers disagree"):
        d._draw_step(dict(state_seq=13), 1000)
