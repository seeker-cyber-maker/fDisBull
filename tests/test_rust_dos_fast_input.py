"""Do not let a strict fast-worker load cancel an input's final acknowledgement."""
import os
from types import SimpleNamespace

import pytest

from fdisbull.rust_dos_acceleration import _input_complete
from fdisbull.rust_dos_probe import RustDOSProbeError
from test_rust_dos_fast_run import _debug, _project


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires stock Rust-DOS")
def test_empty_queue_pending_end_runs_in_owner_then_allows_transfer(tmp_path):
    with _project(tmp_path) as project, _debug(project, tmp_path) as d:
        # At 10 ms the server presses A, at 20 it releases A. The final
        # input_delivered entry isn't emitted until the next input tick.
        key = d.keyboard_press("a", hold_ms=10)
        d.run(guest_ms=20)
        status = d.status()
        assert status["quiescent"] and status["input_queue"] == 0
        assert d.input_result(key["op"])["state"] == "pending"
        result = d.run(guest_ms=500, fast_forward=True, timeout_ms=15000)
        assert result["outcome"] == "guest_time"
        assert result["acceleration"] == dict(method="ordinary", reason="unconfirmed_input")
        assert d.input_result(key["op"])["delivered"]
        continued = d.run(guest_ms=500, fast_forward=True, timeout_ms=15000)
        assert continued["outcome"] == "guest_time"
        assert continued["acceleration"]["method"] == "profile_worker"
        assert d.input_result(key["op"])["delivered"]


@pytest.mark.parametrize("change", [
    dict(state="pending"), dict(state="cancelled"), dict(op=9), dict(kind="resume"),
    dict(end=None), dict(end=dict(type="input_delivered", cause=9)), dict(error="failed"),
    dict(superseded_by=12), None,
])
def test_last_owned_input_requires_terminal_evidence(change):
    calls = []

    def request(method, path, *, timeout):
        calls.append((method, path))
        if change is None:
            raise RustDOSProbeError("record unavailable")
        record = dict(op=10, kind="input", state="done", end=dict(type="input_delivered", cause=10))
        return {**record, **change}

    session = SimpleNamespace(_input_ops={9: "keyboard-type", 10: "click"},
                              probe=SimpleNamespace(_json_request=request))
    assert not _input_complete(session)
    assert calls == [("GET", "/api/ops/10")]


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires stock Rust-DOS")
def test_early_breakpoint_retains_old_timed_resume_until_owner_continues(tmp_path):
    with _project(tmp_path) as project, _debug(project, tmp_path) as d:
        project.analyze()
        point = d.breakpoint("1000:0102")
        early = d.run(guest_ms=25)
        assert early["outcome"] == "breakpoint"
        assert early["status"]["deterministic"]["until_ms"] == early["until_ms"]
        d.delete_breakpoint(point)
        result = d.run(guest_ms=500, fast_forward=True, timeout_ms=15000)
        assert result["outcome"] == "guest_time"
        assert result["acceleration"] == dict(method="ordinary", reason="retained_target")
        assert result["status"]["deterministic"]["until_ms"] is None
        assert result["guest_stop_ns"] // 1_000_000 == result["until_ms"]
        assert not d.closed
