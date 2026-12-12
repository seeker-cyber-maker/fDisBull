"""Admission, cleanup and conflict cases for a bounded profile handoff."""
import os
from pathlib import Path

import pytest

from fdisbull.rust_dos_probe import RustDOSProbeError
from fdisbull.rust_dos_transfer import snapshot
from test_rust_dos_fast_run import _debug, _project
from test_rust_dos_transfer import PROTECTED_LOOP


native = pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires stock Rust-DOS")


@native
@pytest.mark.parametrize("case", ["startup_batch", "watch_or_trace", "port_log", "live_controls"])
def test_fallback_stays_in_owner(tmp_path, case, monkeypatch):
    from fdisbull import rust_dos_acceleration as fast

    with _project(tmp_path) as project, _debug(project, tmp_path) as d:
        if case == "startup_batch":
            (d.game_dir / "AutoExec.Bat").write_text("@REM launch must not recur\r\n")
        elif case == "watch_or_trace":
            d.watchpoint("1000:0200")
        elif case == "port_log":
            d.probe._json_request("POST", "/api/ports", {"enabled": True}, timeout=2)
        elif case == "live_controls":
            d.rewind_start(max_steps=2)

        def unexpected(*a, **kw):
            pytest.fail("Unexpected worker launch")
        monkeypatch.setattr(fast, "RustDOSProbe", unexpected)
        owner = d.probe.process
        result = d.run(guest_ms=500, fast_forward=True)
        assert result["outcome"] == ("watchpoint" if case == "watch_or_trace" else "guest_time")
        assert not result["fast_forward_effective"]
        assert result["acceleration"] == dict(method="ordinary", reason=case)
        assert owner.poll() is None and result["status"]["paused"]
        if case == "port_log":
            assert "error" not in d.probe._json_request("GET", "/api/ports?last_n=1", timeout=2)


@native
@pytest.mark.parametrize("conflict", ["edit", "breakpoint", "queued"])
def test_mutation_between_verification_and_load_is_never_accepted(tmp_path, monkeypatch, conflict):
    with _project(tmp_path) as project, _debug(project, tmp_path) as d:
        original = d.probe.load_state
        before = d.status()
        contacted = []

        def race(path, **options):
            assert options["if_state_seq"] == before["state_seq"]
            contacted.append(path)
            if conflict == "edit":
                d.probe.write_registers({"ax": "0001"}, state_seq=before["state_seq"])
            elif conflict == "breakpoint":
                d.probe.add_breakpoint(before["cs_ip"])
            else:
                d.keyboard_press("x")
            return original(path, **options)
        monkeypatch.setattr(d.probe, "load_state", race)
        with pytest.raises(RustDOSProbeError, match="checkpoint|transfer|state/load"):
            d.run(guest_ms=500, fast_forward=True, timeout_ms=15000)
        assert len(contacted) == 1 and d.closed and d.probe.returncode is not None
        assert not project._live_debuggers


@native
@pytest.mark.parametrize("case", ["before_dispatch", "ambiguous_resume", "changed_stop"])
def test_lost_worker_receipt_never_resubmits_a_resume(tmp_path, monkeypatch, case):
    from fdisbull import rust_dos_acceleration as fast

    with _project(tmp_path) as project, _debug(project, tmp_path) as d:
        initial = snapshot(d.probe)
        original = fast.RustDOSProbe
        workers, resumes = [], []

        class Worker(original):
            def start(self):
                workers.append(self)
                return super().start()

            def frames(self, **kw):
                frame = super().frames(**kw)
                if case == "before_dispatch":
                    def exhausted(*a):
                        raise TimeoutError("expired before dispatch")
                    monkeypatch.setattr(fast, "_remaining", exhausted)
                return frame

            def _json_request(self, method, path, *a, **kw):
                response = super()._json_request(method, path, *a, **kw)
                if path == "/api/control/resume":
                    resumes.append(response["op"])
                    if case == "ambiguous_resume":
                        raise RustDOSProbeError("lost resume acknowledgement")
                return response

        monkeypatch.setattr(fast, "RustDOSProbe", Worker)
        if case == "changed_stop":
            verify = fast._worker_result

            def drift(session, probe, status, *args):
                # Same PC and guest clock, different paused revision.
                probe.write_registers({"di": "1234"}, state_seq=status["state_seq"])
                return verify(session, probe, status, *args)
            monkeypatch.setattr(fast, "_worker_result", drift)
        with pytest.raises((RustDOSProbeError, TimeoutError), match="expired|lost resume|expected stop"):
            d.run(guest_ms=500, fast_forward=True, timeout_ms=15000)
        assert len(workers) == 1 and workers[0].returncode is not None
        if case == "before_dispatch":
            assert not resumes and not d.closed and snapshot(d.probe) == initial
            assert d.run(guest_ms=1)["outcome"] == "guest_time"
        else:
            assert len(resumes) == 1 and d.closed and d.probe.returncode is not None


@native
def test_fast_timeout_reaps_worker_and_preserves_a_resumable_stop(tmp_path):
    with _project(tmp_path) as project, _debug(project, tmp_path) as d:
        result = d.run(guest_ms=600000, fast_forward=True, timeout_ms=2500)
        assert result["timed_out"] and result["outcome"] == "timeout"
        assert result["status"]["paused"] and result["acceleration"]["worker_reaped"]
        assert result["acceleration"]["worker_stop"]["reason"] == "request"
        assert result["guest_stop_ns"] < result["until_ms"] * 1_000_000
        assert d.run(guest_ms=10)["outcome"] == "guest_time"


@native
def test_original_process_can_receive_a_protected_mode_endpoint(tmp_path):
    with _project(tmp_path, PROTECTED_LOOP) as project, _debug(project, tmp_path, real_mode=True) as d:
        assert d.registers()["native_cpu_mode"] == "real"
        result = d.run(guest_ms=500, fast_forward=True, timeout_ms=15000)
        assert result["outcome"] == "guest_time" and result["acceleration"]["worker_reaped"]
        final = snapshot(d.probe, expected_stop=result["status"], allow_mode_change=True)
        assert final["cpu_mode"] == "protected" and final["system"]["code32"]
        assert d.registers()["native_cpu_mode"] == "protected"
        assert d.registers().get("project_address") is None
        assert d.run(guest_ms=1)["outcome"] == "guest_time"


@native
def test_repeated_fast_runs_keep_the_dice_program_interactive(tmp_path):
    source = Path(__file__).parents[1] / "fixtures/freeware-games/five-dice/original/learner/DICE.COM"
    with _project(tmp_path, source.read_bytes()) as project, _debug(project, tmp_path) as d:
        for hold in ("0 0 0 0 0", "1 0 0 0 0"):
            result = d.run(guest_ms=700, fast_forward=True, timeout_ms=10000)
            assert result["outcome"] == "guest_time" and result["acceleration"]["worker_reaped"]
            panel = d.screen_text()["text"].rsplit("FIVE DICE - ", 1)[-1]
            assert panel.startswith("turn 1 category SUM roll 1")
            assert f"Hold:  {hold}" in panel
            if hold.startswith("0"):
                event = d.keyboard_press("1")
                assert d.run(guest_ms=100)["outcome"] == "guest_time"
                assert d.input_result(event["op"])["delivered"]
