"""Single-unit stock step_over with a bounded owned debugger and authored COMs."""
from contextlib import contextmanager
import os
import time

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_backend import RustDOSSession
from fdisbull.rust_dos_probe import RustDOSEditConflict, RustDOSProbe, RustDOSProbeError


CALL = "e80200 ebfe 40 c3"  # CALL 0105 / spin / INC AX / RET


@contextmanager
def _guest(tmp_path, code=CALL, real_mode=False, deterministic=True):
    executable = os.environ.get("RUST_DOS_BIN")
    if not executable:
        pytest.skip("requires stock Rust-DOS")
    game = tmp_path / "guest"
    game.mkdir()
    path = game / "OVER.COM"
    path.write_bytes(bytes.fromhex(code).ljust(0x48, b"\0"))
    with Project.create(tmp_path / "over.fdb", path, image="com") as project:
        project.analyze()
        with project.debugger(executable, game, backend="rust-dos", deterministic=deterministic,
                              real_mode=real_mode) as d:
            yield d


@pytest.mark.parametrize("kwargs", [
    dict(mode=None), dict(mode="out"), dict(mode=1), dict(mode=["over"]),
    dict(mode="over", count=True), dict(mode="over", count=2), dict(mode="over", count=1.0),
    dict(mode="over", timeout_ms=False), dict(mode="over", timeout_ms=0), dict(mode="over", timeout_ms=600001),
])
def test_invalid_parameters_refused_without_transport(kwargs):
    with pytest.raises(ValueError):
        object.__new__(RustDOSSession).step(**kwargs)


@pytest.mark.parametrize("timeout,seq", [(True, 1), (0, 1), (float("nan"), 1), (1, True), (1, None), (1, -2)])
def test_probe_needs_finite_timeout_and_stop(timeout, seq):
    with pytest.raises(RustDOSProbeError, match="positive timeout"):
        object.__new__(RustDOSProbe).step_over(timeout=timeout, if_state_seq=seq)


@pytest.mark.parametrize("real_mode", [False, True])
@pytest.mark.parametrize("deterministic", [False, True])
def test_step_over_call_loop_rep_int_and_ordinary_steps(tmp_path, real_mode, deterministic):
    code = ("e81a00 "                 # CALL 011d
            "b90300 40 e2fd "         # MOV CX,3 / INC AX / LOOP 0106
            "bf4001 b90300 b061 f3aa "  # store three bytes
            "b430 cd21 "              # DOS version
            "b82a4c cd21 "            # exit 42
            "90 40 c3")
    with _guest(tmp_path, code, real_mode, deterministic) as d:
        mode = "real" if real_mode else "v86"

        def over(ip, encoded, delta, reason="breakpoint"):
            old = d.status()
            hit = d.step(mode="over", timeout_ms=6000)
            assert hit["mode"] == "over" and hit["completed"] and hit["steps"] == hit["requested_steps"] == 1
            assert hit["outcome"] == "step" and hit["reason"] == hit["native_stop"]["reason"] == reason
            assert hit["execution_bytes"] == encoded and hit["native_fetch"]
            assert hit["icount_delta"] == hit["status"]["icount"] - old["icount"] == delta
            assert hit["registers"] == hit["native_stop"]["registers"]
            assert int(hit["registers"]["eip"], 16) == ip and hit["status"]["cpu_mode"] == mode
            assert hit["status"]["trace"]["total_recorded"] == old["trace"]["total_recorded"] + 1
            assert hit["status"]["trace"]["enabled"] is False and not d._native_control_ids()
            assert hit["stop"]["instruction_completed"] is None
            return hit["registers"]

        assert over(0x103, "e81a00", 3)["ax"] == "0001"
        over(0x106, "b90300", 1, "step")
        assert d.step(mode="into")["completed"]
        regs = over(0x109, "e2fd", 5)
        assert regs["ax"] == "0004" and regs["cx"] == "0000"
        assert d.step(3)["completed"]
        regs = over(0x113, "f3aa", 1)
        assert regs["cx"] == "0000" and regs["di"] == "0143"
        assert d.memory("1000:0140", length=3)["hex"] == "616161"
        d.step()
        over(0x117, "cd21", 2)
        d.step()
        end = d.step(mode="over")
        assert end["outcome"] == "guest_exit" and end["stop"]["exit_code"] == 42
        assert not end["completed"] and end["steps"] == 0 and end["native_stop"]["reason"] == "program_exit"


@pytest.mark.parametrize("real_mode", [False, True])
@pytest.mark.parametrize("control", ["callee", "return", "watch", "wide"])
def test_step_over_keeps_operator_stops_without_a_later_return_trap(tmp_path, real_mode, control):
    watch = control in ("watch", "wide")
    program = "e80200 ebfe c606400102 c3" if watch else CALL
    with _guest(tmp_path, program, real_mode) as d:
        if watch:
            key = d.watchpoint("1000:0140", length=5 if control == "wide" else 1)["watchpoint_id"]
        else:
            address = "1000:0103" if control == "return" else "1000:0105"
            key = d.breakpoint(address)["breakpoint_id"]
        hit = d.step(mode="over")
        assert hit["breakpoint_id"] == key
        assert hit["outcome"] == ("watchpoint" if watch else "breakpoint")
        assert hit["completed"] is (control == "return") and hit["steps"] == int(hit["completed"])
        assert hit["icount_delta"] == (2 if watch else 3 if control == "return" else 1)
        assert hit["registers"]["sp"] == ("FFFE" if control == "return" else "FFFC")
        assert d._native_control_ids() == {key}
        if control != "return":
            # The interrupted step-over target must not spuriously stop the next resume.
            resumed = d.run(guest_ms=2, timeout_ms=5000)
            assert resumed["outcome"] == "guest_time" and d.registers()["ip"] == "0103"
            assert d._native_control_ids() == {key}


def test_fallthrough_without_return_is_not_completion(tmp_path):
    with _guest(tmp_path, "e80000 ebfe") as d:
        hit = d.step(mode="over")
        assert hit["native_stop"]["target"] and hit["icount_delta"] == 1
        assert hit["outcome"] == "step_mismatch" and hit["registers"]["sp"] == "FFFC"
        assert hit["steps"] == 0 and not hit["completed"] and not d.closed


@pytest.mark.parametrize("real_mode", [False, True])
def test_nonreturning_call_closes_once_on_outer_deadline(tmp_path, monkeypatch, real_mode):
    with _guest(tmp_path, "e80200 ebfe ebfe", real_mode) as d:
        send = d.probe.step_over
        calls = []
        deadline = time.monotonic() + 1.5

        def record(**kwargs):
            calls.append(kwargs)
            assert d.probe._request_deadline == deadline
            return send(**kwargs)

        monkeypatch.setattr(d.probe, "step_over", record)
        with d.probe.request_budget(deadline), pytest.raises(RustDOSProbeError):
            d.step(mode="over", timeout_ms=30000)
        assert len(calls) == 1 and 0 < calls[0]["timeout"] <= 1.5
        assert d.closed and d.probe.returncode is not None and not d.project._live_debuggers


@pytest.mark.parametrize("failure", ["lost_reply", "registers", "target", "op", "trace"])
def test_dispatched_unconfirmed_step_is_never_replayed(tmp_path, monkeypatch, failure):
    with _guest(tmp_path) as d:
        request = d.probe._json_request
        calls = []

        def changed(method, path, *args, **kwargs):
            response = request(method, path, *args, **kwargs)
            if path == "/api/control/step_over":
                calls.append(response["op"])
                if failure == "lost_reply":
                    raise RustDOSProbeError("lost step reply")
                if failure == "registers":
                    response["registers"]["eax"] = "FFFFFFFF"
                if failure == "target":
                    response["target"] = "00000"
            if path.startswith("/api/ops/") and failure == "op":
                response["state"] = "superseded"
            if path.startswith("/api/trace?") and failure == "trace":
                response["entries"][0]["bytes"] = "90"
            return response

        monkeypatch.setattr(d.probe, "_json_request", changed)
        with pytest.raises(RustDOSProbeError):
            d.step(mode="over")
        assert len(calls) == 1 and d.closed and d.probe.returncode is not None


@pytest.mark.parametrize("fault", ["foreign", "stale_arm", "refused", "expired"])
def test_predispatch_refusal_preserves_stopped_guest(tmp_path, monkeypatch, fault):
    with _guest(tmp_path) as d:
        before = d.status()
        request = d.probe._json_request
        calls = []

        def guarded(method, path, *args, **kwargs):
            if path == "/api/control/step_over":
                calls.append(path)
                if fault == "refused":
                    raise RustDOSEditConflict("issued with stale state")
                pytest.fail("unexpected control dispatch")
            response = request(method, path, *args, **kwargs)
            if method == "POST" and path == "/api/trace" and fault == "stale_arm" and response["active"]:
                response["state_seq"] += 1
            return response

        if fault == "foreign":
            d.probe.trace_start(count=3)
        with monkeypatch.context() as patch:
            patch.setattr(d.probe, "_json_request", guarded)
            deadline = time.monotonic() - 1 if fault == "expired" else None
            with d.probe.request_budget(deadline), pytest.raises((ValueError, TimeoutError)):
                d.step(mode="over")
        assert not d.closed and len(calls) == int(fault == "refused")
        after = d.status()
        assert after["paused"] and after["trace"]["active"] == (fault == "foreign")
        for field in ("state_seq", "stop_seq", "icount", "cs_ip"):
            assert before[field] == after[field]
        if fault == "foreign":
            assert after["trace"]["remaining"] == 3
            d.probe.trace_stop()
        assert d.step(mode="over")["completed"]


def test_active_and_frozen_histories_are_recoverable(tmp_path):
    with _guest(tmp_path, "40 43 ebfe") as d:
        ranges = [dict(address="1000:0140", length=1)]
        d.cpu_delta_start(ranges, max_steps=3)
        with pytest.raises(ValueError, match="history"):
            d.step(mode="over")
        d.cpu_delta_record(1)
        d.cpu_delta_rewind(1)
        with pytest.raises(ValueError, match="frozen"):
            d.step(mode="over")
        assert d.cpu_delta_recover()["full_native_anchor_loaded"]
        d.rewind_start()
        with pytest.raises(ValueError, match="history"):
            d.step(mode="over")
        assert d.rewind_status()["valid"] and not d.closed


def test_checked_points_and_layers_require_ordinary_stepping(tmp_path):
    with _guest(tmp_path) as d:
        point = d.breakpoint("1000:0140", access="rw", view="instruction")
        with pytest.raises(ValueError, match="isolated"):
            d.step(mode="over")
        d.delete_breakpoint(point["breakpoint_id"])
        layer = d.layer_patch("skip", "1000:0100", kind="execute", expected_hex="e8", data_hex="90")
        with pytest.raises(ValueError, match="layers"):
            d.step(mode="over")
        assert d.layers()["active"] == [layer["layer"]] and d.registers()["ip"] == "0100"


@pytest.mark.parametrize("real_mode", [False, True])
def test_conditional_rep_stops_before_full_count_then_plain_branch(tmp_path, real_mode):
    # Search for zero, which appears in the first of three bytes.
    with _guest(tmp_path, "bf4001 b90300 b000 f2ae ebfe", real_mode) as d:
        d.step(3)
        hit = d.step(mode="over")
        assert hit["completed"] and hit["steps"] == 1 and hit["execution_bytes"] == "f2ae"
        assert hit["registers"]["di"] == "0141" and hit["registers"]["cx"] == "0002"
        jump = d.step(mode="over")
        assert jump["completed"] and jump["icount_delta"] == 1 and jump["execution_bytes"] == "ebfe"
        assert jump["native_stop"]["reason"] == "step" and jump["registers"]["ip"] == "010A"
