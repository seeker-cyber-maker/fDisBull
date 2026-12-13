"""One guest value-change stop per changed range, including split writes."""
from pathlib import Path
import os

import pytest

from fdisbull.rust_dos_probe import RustDOSProbeError
from test_rust_dos_layers import machine, start


LIVE = pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
REFERENCE = pytest.mark.skipif(not os.environ.get("FDISBULL_DOSBOX"), reason="requires FDISBULL_DOSBOX")
# A doubleword and a word each straddle a four-byte boundary. The last
# store touches just byte seven. An extra instruction separates all stops.
CODE = bytes.fromhex("66c706420111223344 90 c70643015566 90 c606470177 90 ebfe").ljust(0x140, b"\0")
EXPECTED = [(0x109, "0000112233440000"), (0x110, "0000115566440000"), (0x116, "0000115566440077")]


@LIVE
@REFERENCE
@pytest.mark.parametrize("real", [True, False])
def test_wide_watch_triggers_once_per_changed_store(tmp_path, real):
    with machine(tmp_path, CODE.hex()) as p:
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            exe = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with p.debugger(exe, tmp_path / "game", backend=backend, deterministic=rust,
                            real_mode=rust and real) as d:
                point = d.breakpoint("1000:0140", access="w", length=8)
                end = d.breakpoint("1000:0117")
                prior = "00" * 8
                for index, (pc, data) in enumerate(EXPECTED):
                    hit = d.run(timeout_ms=5000)
                    assert hit["outcome"] == ("watchpoint" if rust else "breakpoint")
                    assert int(d.registers()["ip"], 16) == pc
                    assert d.memory("1000:0140", length=8)["hex"] == data
                    if rust:
                        assert hit["breakpoint_id"] == point["breakpoint_id"]
                        why = hit["stop_reason"]
                        assert why["kind"] == "breakpoint" and why["observation"] == "value_change"
                        assert hit["stop"]["registers_stage"] == "after-value-change"
                        assert hit["stop"]["causing_instruction"] is None
                        assert hit["stop"]["instruction_completed"] is None
                        activity = why["range_change"]
                        assert (activity["before_hex"], activity["after_hex"]) == (prior, data)
                        assert activity["changed_offsets"] == [[2, 3, 4, 5], [3, 4], [7]][index]
                        assert len(activity["rearmed"]) == int(index != 2)
                        assert not activity["hardware_bus_observed"]
                    prior = data
                finished = d.run(timeout_ms=5000)
                assert finished["outcome"] == "breakpoint"
                if rust:
                    assert finished["breakpoint_id"] == end["breakpoint_id"]
                    d.delete_breakpoint(point)
                    assert not d.probe.watchpoints()["watchpoints"]
                    assert d._native_control_ids() == {end["breakpoint_id"]}
    assert Path(tmp_path, "game", "LOOP.COM").read_bytes() == CODE


@LIVE
@pytest.mark.parametrize("length,native", [(3, 2), (7, 3), (256, 64)])
def test_range_identity_and_partial_step_then_restore(tmp_path, length, native):
    with machine(tmp_path, CODE.hex()) as p, start(p, tmp_path) as d:
        point = d.breakpoint("1000:0140", access="w", length=length)
        key = point["breakpoint_id"]
        assert d._native_control_ids() == {key}
        assert len(d.probe.watchpoints()["watchpoints"]) == native
        assert d.controls()["breakpoints"][0]["params"]["length"] == length
        saved = d.save_experiment("range", script={
            "format": "fdisbull-script-1", "backend": "rust-dos",
            "steps": [{"op": "run", "expect": "watchpoint"}]})
        hit = d.step(20)
        assert not hit["completed"] and hit["reason"] == "watchpoint" and hit["breakpoint_id"] == key
        change = hit["stop_reason"]["range_change"]
        assert change["changed_offsets"] == list(range(2, min(length, 6)))
        d.delete_breakpoint(key)
        assert not d.probe.watchpoints()["watchpoints"]
        restored = d.restore_experiment(saved["artifact"])
        assert restored["controls"]["breakpoints"][key]["breakpoint_id"] == key
        again = d.run(guest_ms=10)
        assert again["stop_reason"]["range_change"] == change
        assert d._native_control_ids() == {key}


@LIVE
def test_operator_edit_and_ram_layer_become_the_new_watch_baseline(tmp_path):
    with machine(tmp_path, CODE.hex()) as p, start(p, tmp_path) as d:
        point = d.watchpoint("1000:0140", length=8)
        d.write_memory("1000:0140", "aabbccdd", expected_hex="00000000")
        d.layer_patch("control", "1000:0146", kind="ram", expected_hex="0000", data_hex="5678")
        hit = d.run(guest_ms=10)
        why = hit["stop_reason"]
        assert why["breakpoint_id"] == point["watchpoint_id"]
        assert why["range_change"]["before_hex"] == "aabbccdd00005678"
        assert why["range_change"]["after_hex"] == "aabb112233445678"
        assert why["range_change"]["changed_offsets"] == [2, 3, 4, 5]
        d.layers([])
        following = d.run(guest_ms=10)["stop_reason"]["range_change"]
        assert following["before_hex"] == "aabb112233440000"
        assert following["changed_offsets"] == [3, 4]


@LIVE
def test_range_ownership_and_control_isolation(tmp_path):
    with machine(tmp_path, CODE.hex()) as p, start(p, tmp_path) as d:
        watch = d.watchpoint("1000:0140", length=7)
        child = watch["watchpoints"][0]["native_parts"][1]["addr"]
        key = watch["watchpoint_id"]
        for address, width in [("1000:013f", 2), ("1000:0143", 1), ("1000:0144", 8)]:
            with pytest.raises(ValueError, match="overlap"):
                d.watchpoint(address, length=width)
        with pytest.raises(ValueError, match="complete"):
            d.delete_watchpoint("wp:" + child)
        with pytest.raises(ValueError, match="bounded"):
            d.resume()
        with pytest.raises(ValueError, match="bounded"):
            d.trace(count=2)
        assert d._native_control_ids() == {key}
        d.probe.remove_watchpoint(child)
        with pytest.raises(ValueError, match="externally changed"):
            d.run(guest_ms=10)
        assert d.registers()["ip"] == "0100"
        d.probe.add_watchpoint(child, length=2)
        hit = d.run(guest_ms=10)
        assert hit["stop_reason"]["kind"] == "watchpoint"
        assert hit["watchpoint_id"] == key
        d.delete_watchpoint(watch)
        narrow = d.watchpoint("1000:0144", length=2)
        with pytest.raises(ValueError, match="overlap"):
            d.watchpoint("1000:0140", length=8)
        assert d._native_control_ids() == {narrow["watchpoint_id"]}


@LIVE
@pytest.mark.parametrize("phase", ["register", "refresh", "remove"])
def test_uncertain_partial_range_mutation_reaps_without_retry(tmp_path, monkeypatch, phase):
    with machine(tmp_path, CODE.hex()) as p, start(p, tmp_path) as d:
        if phase != "register":
            point = d.breakpoint("1000:0140", access="w", length=8)
        request = d.probe._json_request
        log = []

        def interrupt(method, path, *args, **kwargs):
            reply = request(method, path, *args, **kwargs)
            if path.startswith("/api/watchpoints") and method in ("POST", "DELETE"):
                log.append(method)
                if len(log) == (1 if phase == "refresh" else 2):
                    raise RustDOSProbeError("range reply lost")
            return reply

        monkeypatch.setattr(d.probe, "_json_request", interrupt)
        with pytest.raises(RustDOSProbeError, match="range reply lost"):
            if phase == "register":
                d.watchpoint("1000:0140", length=8)
            elif phase == "refresh":
                d.run(timeout_ms=5000)
            else:
                d.delete_breakpoint(point)
        assert log == {"register": ["POST", "POST"], "refresh": ["POST"],
                       "remove": ["DELETE", "DELETE"]}[phase]
        assert d.closed and not p._live_debuggers


def test_exact_cover_of_every_accepted_width():
    from fdisbull.rust_dos_ranges import _parts

    for size in range(1, 257):
        for base in (0x1501, 0x9ffff - size + 1):
            addresses = []
            for addr, width in _parts(base, size):
                assert width in (1, 2, 4)
                addresses.extend(range(int(addr, 16), int(addr, 16) + width))
            assert addresses == list(range(base, base + size))


def _trial(d, step=None):
    return d.save_experiment("wide", script={
        "format": "fdisbull-script-1", "backend": "rust-dos",
        "steps": [step or {"op": "run", "expect": "watchpoint"}]})["artifact"]


@LIVE
@pytest.mark.parametrize("order", ["narrow_first", "wide_first", "adjacent_wide"])
def test_adjacent_changes_and_next_pc_share_one_stop_across_restore(tmp_path, order):
    code = bytes.fromhex("66c706460111223344 90 ebfe").ljust(128, b"\0")
    with machine(tmp_path, code.hex()) as p, start(p, tmp_path) as d:
        specs = [("0140", 8), ("0148", 8 if order == "adjacent_wide" else 2)]
        if order == "narrow_first":
            specs.reverse()
        points = [d.watchpoint("1000:" + ip, length=length) for ip, length in specs]
        keys = [pt["watchpoint_id"] for pt in points]
        assert [item["watchpoint_id"] for item in points[-1]["watchpoints"]] == keys
        pc = d.breakpoint("1000:0109")["breakpoint_id"]
        saved = _trial(d)
        for attempt in range(2):
            if attempt:
                d.restore_experiment(saved)
            result = d.run(guest_ms=10)
            reason = result["stop_reason"]
            assert result["outcome"] == reason["kind"] == "watchpoint"
            assert reason["breakpoint_ids"] == [*keys, pc]
            assert reason["execution_breakpoint_ids"] == [pc]
            changes = reason["range_changes"]
            assert {key: changes[key]["changed_offsets"] for key in keys} == {
                key: ([6, 7] if ip == "0140" else [0, 1]) for key, (ip, _) in zip(keys, specs, strict=True)}
            here = _trial(d)
            assert d.step()["reason"] == "step" and d.registers()["ip"] == "010A"
            d.restore_experiment(here)
            assert d.step()["reason"] == "step" and d.registers()["ip"] == "010A"


@LIVE
@pytest.mark.parametrize("via_step", [False, True])
def test_adjacent_hook_consumed_once_in_registration_order(tmp_path, via_step):
    code = bytes.fromhex("66c706460111223344 90 ebfe").ljust(128, b"\0")
    with machine(tmp_path, code.hex()) as p, start(p, tmp_path) as d:
        hook = d.hook("1000:0140", access="w", length=8, actions=[
            {"op": "registers", "registers": {"eax": {"expected": 0, "value": 99}}}])
        normal = d.watchpoint("1000:0148", length=2)
        first = hook["breakpoints"][0]
        saved = _trial(d)
        for attempt in range(2):
            if attempt:
                d.restore_experiment(saved)
            result = d.step(5) if via_step else d.run(guest_ms=5, stop_on_hook=True)
            assert result["outcome"] == "hook"
            assert result["stop_reason"]["breakpoint_ids"] == [first, normal["watchpoint_id"]]
            assert [hit["hit"] for hit in result["hook_hits"]] == [1]
            assert int(d.registers()["eax"], 16) == 99 and not d.hooks()["hooks"]
            assert d._native_control_ids() == {normal["watchpoint_id"]}


@LIVE
@pytest.mark.parametrize("step", [None, {"op": "step", "count": 1}])
def test_trial_compares_change_in_second_native_chunk(tmp_path, step):
    with machine(tmp_path, CODE.hex()) as p, start(p, tmp_path) as d:
        alt = p.debug_layer("sibling", kind="ram", patches=[
            dict(address="1000:0107", expected_hex="3344", data_hex="5566")])["layer"]
        d.breakpoint("1000:0140", access="w", length=8)
        saved = _trial(d, step)
        result = d.compare_experiment(saved, layers=[alt])
        assert result["ok"] and result["comparison"]["observed_difference"]
        difference = result["comparison"]["steps"][0]
        assert difference["baseline"]["stop_reason"]["ranges"][0]["after_hex"] == "0000112233440000"
        assert difference["layer"]["stop_reason"]["ranges"][0]["after_hex"] == "0000112255660000"


@LIVE
def test_lost_step_reply_cannot_leave_a_stale_range_baseline(tmp_path, monkeypatch):
    with machine(tmp_path, CODE.hex()) as p, start(p, tmp_path) as d:
        d.watchpoint("1000:0140", length=8)
        step = d.probe.step

        def lost(*args, **kwargs):
            assert step(*args, **kwargs)["reason"] == "watchpoint"
            raise RustDOSProbeError("lost paused step")

        monkeypatch.setattr(d.probe, "step", lost)
        with pytest.raises(RustDOSProbeError, match="lost paused step"):
            d.step(5)
        assert d.closed and not p._live_debuggers


@LIVE
@pytest.mark.parametrize("operation", [
    {"op": "step", "expect": "hook"},
    {"op": "run", "guest_ms": 10, "stop_on_hook": True, "expect": "hook"},
])
def test_hook_expectation_does_not_consume_an_independent_watch(tmp_path, operation):
    # One dword stores into both an eight-byte hook and an independent watch.
    # The following INC is only allowed to execute in a new request.
    code = bytes.fromhex("66c706460111223344 40 ebfe").ljust(128, b"\0")
    with machine(tmp_path, code.hex()) as p, start(p, tmp_path) as d:
        d.hook("1000:0140", access="w", length=8, actions=[
            {"op": "registers", "registers": {"eax": {"expected": 0, "value": 99}}}])
        watch = d.watchpoint("1000:0148", length=2)
        route = {"format": "fdisbull-script-1", "steps": [
            operation, {"op": "status"}, {"op": "registers"}, {"op": "step"}]}
        report = d.script(script=route, timeout_ms=10000)
        assert not report["ok"] and report["error"]["index"] == 3, report["error"]
        assert "operator" in report["error"]["message"]
        result = report["steps"][0]["result"]
        assert result["coincident_operator_stop"] is True
        assert watch["watchpoint_id"] in result["stop_reason"]["breakpoint_ids"]
        assert d.registers()["ip"] == "0109" and int(d.registers()["eax"], 16) == 99
        assert d.step()["completed"] and int(d.registers()["eax"], 16) == 100
