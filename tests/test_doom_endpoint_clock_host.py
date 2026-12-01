import time

import pytest

from tests.support.doom_endpoint_clock import (
    validate_observation,
    summarize,
    receipt,
)


def make_obs(backend, start, end, start_clock, end_clock, delta=0, atomic=True, endpoint_kind="pre-increment source stop", unit=None):
    if unit is None:
        unit = "QEMU_CLOCK_VIRTUAL_nanoseconds" if backend == "qemu-dos" else "PIC_Ticks_milliseconds"
    return {
        "source_sha256": "a" * 64,
        "runtime_sha256": ("b" if backend == "qemu-dos" else "c") * 64,
        "backend": backend,
        "start_tic": start,
        "end_tic": end,
        "engine_clock": {"unit": unit, "start": start_clock, "end": end_clock},
        "bda": {"delta": delta},
        "endpoint_kind": endpoint_kind,
        "endpoint_atomicity": {"atomic": atomic},
    }


def test_64_tic_span_within_band_cannot_establish_phase_artifact():
    q = make_obs("qemu-dos", 0, 64, 0, 1_828_571_428)
    d = make_obs("dosbox", 0, 64, 0, 1829)
    s = summarize(q, d)
    assert s["classification"] == "inconclusive"
    assert s["qemu"]["within_nominal_band"] and s["dosbox"]["within_nominal_band"]
    assert s["span_ticks"] == 64


def test_slow_dosbox_span_cannot_establish_execution_rate_difference():
    q = make_obs("qemu-dos", 0, 64, 0, 1_828_571_428)
    d = make_obs("dosbox", 0, 64, 0, 2000)
    s = summarize(q, d)
    assert s["classification"] == "inconclusive"
    assert s["qemu"]["within_nominal_band"] and not s["dosbox"]["within_nominal_band"]


def test_qemu_off_nominal_inconclusive():
    q = make_obs("qemu-dos", 0, 64, 0, 2_000_000_000)
    d = make_obs("dosbox", 0, 64, 0, 1829)
    s = summarize(q, d)
    assert s["classification"] == "inconclusive"


def test_mismatched_span_rejected():
    q = make_obs("qemu-dos", 0, 64, 0, 1_828_571_428)
    d = make_obs("dosbox", 0, 65, 0, 1829)
    with pytest.raises(ValueError):
        summarize(q, d)


def test_mismatched_start_rejected():
    q = make_obs("qemu-dos", 1, 65, 0, 1_828_571_428)
    d = make_obs("dosbox", 0, 64, 0, 1829)
    with pytest.raises(ValueError):
        summarize(q, d)


def test_clock_regression_rejected():
    q = make_obs("qemu-dos", 0, 64, 5, 1)
    with pytest.raises(ValueError):
        validate_observation(q)


def test_contradictory_recorded_clock_delta_rejected():
    q = make_obs("qemu-dos", 0, 64, 5, 10)
    q["engine_clock"]["delta"] = 6
    with pytest.raises(ValueError, match="delta disagrees"):
        validate_observation(q)


def test_wrong_unit_rejected():
    q = make_obs("qemu-dos", 0, 64, 0, 1_828_571_428, unit="PIC_Ticks_milliseconds")
    with pytest.raises(ValueError):
        validate_observation(q)


def test_nonatomic_rejected():
    q = make_obs("qemu-dos", 0, 64, 0, 1_828_571_428, atomic=False)
    with pytest.raises(ValueError):
        validate_observation(q)


def test_wrong_endpoint_kind_rejected():
    q = make_obs("qemu-dos", 0, 64, 0, 1_828_571_428, endpoint_kind="post")
    with pytest.raises(ValueError):
        validate_observation(q)


@pytest.mark.parametrize("backends", [("dosbox", "qemu-dos"), ("dosbox", "dosbox"),
                                      ("qemu-dos", "qemu-dos")])
def test_misidentified_clock_pair_rejected(backends):
    rows = [make_obs(backend, 0, 1, 0, 30) for backend in backends]
    with pytest.raises(ValueError, match="one qemu-dos"):
        summarize(*rows)


def test_receipt_validates_source_and_both_runtime_hashes():
    q = make_obs("qemu-dos", 0, 64, 0, 1_828_571_428)
    d = make_obs("dosbox", 0, 64, 0, 1829)
    hashes = {"qemu": q["runtime_sha256"], "dosbox": d["runtime_sha256"]}
    for source, runtimes in (("", hashes), ("0" * 64, hashes),
                             (q["source_sha256"], {}),
                             (q["source_sha256"], {**hashes, "dosbox": "short"}),
                             (q["source_sha256"], {**hashes, "qemu": hashes["dosbox"]})):
        with pytest.raises(ValueError):
            receipt(source, runtimes, q, d)
    for advanced, reason in [(0, "engine_local_clocks_with_debugger_stops"),
                             (1, "dosbox_clock_advanced_while_stopped")]:
        d["stopped_clock_drift"] = dict(advanced_ms=advanced,
                                        clock_advances_while_stopped=bool(advanced))
        r = receipt(q["source_sha256"], hashes, q, d)
        assert r["summary"] == summarize(q, d)
        assert r["summary"]["classification"] == "inconclusive"
        assert r["summary"]["reason"] == reason


def test_dosbox_uses_next_breakpoint_even_when_step_has_reached_end_tic():
    from test_doom_timing_bda_paired_native import _dosbox_run_endpoint_span
    calls = []

    def session_call(method, params=None):
        calls.append(method)
        return {"execution.step": {"stop_reason": {"kind": "step"}},
                "breakpoints.create": {"breakpoint_id": "bp"},
                "execution.continue": {"operation_id": "go"}}[method]

    def wait(bp, operation, *, deadline, verify_placement):
        assert (bp, operation) == ("bp", "go")
        calls.append("wait")

    result = _dosbox_run_endpoint_span(session_call, lambda: 121, wait, {},
                                       120, 121, time.monotonic() + 1)
    assert result == (1, 0)
    assert calls == ["execution.step", "breakpoints.create", "execution.continue", "wait"]


def test_dosbox_endpoint_requires_current_instruction_and_source_counter():
    from test_doom_timing_bda_paired_native import _require_dosbox_endpoint
    site = dict(cs_base=0x1000, ip=16, runtime_address=0x1010, runtime_target=0x1020)
    _require_dosbox_endpoint(site, 0x1010, 0x1020)
    for invalid in ({**site, "ip": 22}, {**site, "runtime_target": 0x1030}):
        with pytest.raises(AssertionError):
            _require_dosbox_endpoint(invalid, 0x1010, 0x1020)


def test_dosbox_endpoint_clock_excludes_probe_and_source_placement(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import test_doom_timing_bda_paired_native as collector

    # Charge the soft clock heavily for source matching and for the stopped
    # drift probe. An incorrectly placed endpoint sample includes these charges.
    clock = SimpleNamespace(ms=0, tic=64, fast=False, running=False, breakpoint=False)
    owner = SimpleNamespace(poll=lambda: 0, returncode=0)
    site = dict(cs=8, cs_base=0x1000, ip=16, runtime_address=0x1010,
                runtime_target=0x1020, runtime_bytes="ff0520100000")

    def place(view, image):
        clock.ms += 700
        return site

    def rpc(method, params=None, **options):
        if method == "session.start":
            return {"session_id": "session"}
        if method == "state.get_registers":
            return {"cpu_mode": "real"}
        if method == "execution.timing":
            clock.fast = params.get("fast_forward", clock.fast)
            if clock.running:
                clock.ms += 800
                clock.tic += 1
            return {"guest_ticks": clock.ms, "fast_forward": clock.fast}
        if method == "breakpoints.create":
            clock.breakpoint = True
            return {"breakpoint_id": "bp"}
        if method == "execution.continue":
            clock.running = True
            return {"operation_id": "run"}
        if method == "execution.pause":
            clock.running = False
            return {"operation_id": "pause"}
        if method == "execution.step":
            clock.tic += 1
            return {"stop_reason": {"kind": "step"}}
        if method == "execution.wait":
            if not clock.breakpoint:
                return {"state": "stopped", "stop_reason": {"kind": "pause"}}
            clock.breakpoint = clock.running = False
            clock.tic = max(clock.tic, 120)
            clock.ms += 29
            return {"state": "stopped", "stop_reason": {"kind": "breakpoint",
                                                        "breakpoint_id": "bp"}}
        pytest.fail(f"unexpected RPC method {method}")

    source = tmp_path / "source"
    source.mkdir()
    executable = source / "DOOM.EXE"
    executable.write_bytes(b"authored clock test")
    monkeypatch.setattr(collector, "PINS", {"DOOM.EXE": collector._sha(executable)})
    monkeypatch.setattr(collector, "load_runtime_le_carrier", lambda data: None)
    monkeypatch.setattr(collector, "reach_site", lambda view, image: None)
    monkeypatch.setattr(collector, "placement", place)
    monkeypatch.setattr(collector, "dosbox_read", lambda view, space, addr, length:
                        (clock.tic if space == "linear" else 0).to_bytes(length, "little"))
    monkeypatch.setattr(collector, "DOSBoxRPC", lambda *args:
                        SimpleNamespace(process=owner, call=rpc, close=lambda: None))
    monkeypatch.setattr(collector.time, "sleep", lambda seconds:
                        setattr(clock, "ms", clock.ms + round(1000 * seconds)))
    result = collector._dosbox_measure(tmp_path, source, executable, target_start_tic=120,
                                       end_tic=121, endpoint_spans=2)
    assert result["stopped_clock_drift"]["advanced_ms"] == 250
    assert result["engine_clock"]["delta"] == 58
    assert [span["engine_clock"]["delta"] for span in result["endpoint_spans"]] == [29, 29]
    assert result["intermediate_execution_breakpoints"] == 1
    assert result["guest_continues"] == 2
    assert result["pre_window_acquisition"]["settle_end_tic"] == result["warm_up"]["start_tic"]
