"""Only authored DOS fixtures may be used for debugger acceptance."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock

import pytest

from fdisbull.doctor import _rust_dos_pacing, doctor


def test_rust_dos_doctor_refuses_qemu_options(tmp_path):
    result = doctor(backend="rust-dos", executable=sys.executable, kernel="unused", output=tmp_path / "out")
    assert result["status"] == "failed" and not result["native_state_restored"]
    assert "QEMU" in result["checks"][-1]["error"]
    assert result["artifacts"] == {}


@pytest.mark.parametrize("backend, option", [("dosbox", True), ("rust-dos", 1), ("rust-dos", "false")])
def test_native_doctor_requires_explicit_boolean_and_backend(backend, option):
    with pytest.raises(ValueError, match="native_extensions"):
        doctor(backend=backend, executable=sys.executable, native_extensions=option)


def test_native_doctor_pacing_requires_owner_progress():
    debug = Mock()
    counts = dict(activated_batches=3, released_batches=3, external_batches=0, advanced_ns=750000000)
    result = dict(outcome="guest_time", fast_forward_requested=True, guest_stop_ns=750000000,
                  until_ms=750, fast_forward_effective=True,
                  acceleration=dict(method="native_fast_resume", verified_transfers=0,
                                    batching=dict(counts, observed=True, complete=True),
                                    owner_stop_seq=12, pacing_evidence="native_batches", native_toggle=True),
                  status=dict(stop=dict(seq=12, reason="time", fast_resume=counts)))
    debug.run.return_value = result
    assert _rust_dos_pacing(debug)["verified_transfers"] == 0
    result["acceleration"]["batching"]["released_batches"] -= 1
    with pytest.raises(RuntimeError, match="native fast resume"):
        _rust_dos_pacing(debug)


@pytest.mark.parametrize("native", [False, True])
def test_native_doctor_requires_and_exercises_an_explicit_binary(tmp_path, native):
    executable = os.environ.get("FDISBULL_NATIVE_RUST_DOS_BIN" if native else "RUST_DOS_BIN")
    if not executable:
        pytest.skip("requires a selected Rust-DOS binary")
    target = tmp_path / "acceptance"
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
    proc = subprocess.run([sys.executable, "-m", "fdisbull", "doctor", "--backend", "rust-dos",
                           "--executable", executable, "--native-extensions", "--output", str(target)],
                          timeout=120, capture_output=True, text=True, env=env)
    report = json.loads(proc.stdout)["result"]
    assert json.loads((target / "receipt.json").read_text())["checks"] == report["checks"]
    if not native:
        assert proc.returncode and report["status"] == "failed"
        assert "no supported native extensions" in report["checks"][-1]["error"]
        return
    assert proc.returncode == 0 and report["status"] == "passed", report["checks"][-1]
    assert report["native_state_restored"] and report["pacing"]["verified_transfers"] == 0
    extensions = report["native_extensions"]
    assert extensions["overlay"]["fetch"]["verified"] is True
    assert extensions["draw"]["exact_renderer_boundary"] is False
    assert extensions["retrace"]["retrace"]["single"] is True
    assert extensions["render"]["host_present_observed"] is False
    assert "next_render_v1" in extensions["exercised"]
    assert "run_data_multi_v1" in extensions["exercised"]
    assert set(extensions["exercised"]).isdisjoint(extensions["not_exercised"])
    assert sorted(extensions["exercised"] + extensions["not_exercised"]) == extensions["negotiated"]
    read, store = extensions["range"]["accesses"]
    assert read["access"] == "r" and store["access"] == "w" and not store["changed"]
    assert read["matched_points"] == store["matched_points"] == 2


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
def test_rust_dos_doctor_cli(tmp_path):
    target = tmp_path / "evidence"
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
    proc = subprocess.run([sys.executable, "-m", "fdisbull", "doctor", "--backend", "rust-dos",
                           "--executable", os.environ["RUST_DOS_BIN"], "--boot-timeout-ms", "45000",
                           "--output", str(target)], timeout=120, capture_output=True, text=True, env=env)
    assert proc.stdout, proc.stderr
    report = json.loads(proc.stdout)["result"]
    assert proc.returncode == 0 and report["status"] == "passed", report["checks"][-1]
    assert report["backend"] == "rust-dos" and report["native_state_restored"]
    assert report["capabilities"]["deterministic"] and report["limitations"]["not_exercised"]
    assert report["mouse_observation"]["guest_xy"] == [80, 40]
    assert report["authored_target_sha256"] == "2b1c3760c9c83ddbc477f9a41575803faceb9e43b8425c894503b090c6573546"
    pacing = report["pacing"]
    assert pacing["guest_ms"] == 750 and not pacing["speed_measured"]
    if pacing["method"] == "ordinary":
        assert pacing["fallback"] and not pacing["batching_observed"]
    else:
        assert pacing["method"] == "profile_worker" and pacing["worker_reaped"]
        assert pacing["verified_transfers"] == 2
        assert pacing["batching_observed"] is (pacing["complete"] and pacing["consecutive"] >= 2)
    over = report["video_step"]
    assert over["instruction"] == "cd10" and over["native_fetch"] and over["icount_delta"] > 0
    assert over["stack_preserved"] and (over["before"], over["after"]) == ("0x10003", "0x10005")
    video = report["mode13h"]
    assert video["vram_sha256"] == sha256(bytes(64000)).hexdigest()
    assert video["frame_relation"] == "independent" and len(video["frame_sha256"]) == 64
    assert [s["vram_offset"] for s in video["samples"]] == [0, 63999]
    assert all(s["vram_byte"] == 0 and s["rgb"] == [0, 0, 0] for s in video["samples"])
    if video["dac"]:
        assert all(s["dac_matches_rgb"] is True for s in video["samples"])
    checked = report["counter_access"]
    assert checked["view"] == "instruction" and not checked["hardware_bus_observed"]
    assert checked["seeded_counter_hex"] == "1111"
    read, write = checked["accesses"]
    assert [(op["project_instruction"], op["access"], op["offset"]) for op in (read, write)] == [
        ("0x1000a", "r", 8), ("0x1000e", "w", 256)]
    for op in (read, write):
        assert op["native_fetch"] and not op["changed"]
        assert op["before_hex"] == op["after_hex"] == "1111"
        assert op["segment"] == "ds" and op["length"] == 2
    assert report["substitution"] == dict(method="paused_substitution", native_fetch=False,
                                           project_address="0x10012", ram_bytes="90", execution_bytes="40",
                                           ax_before="1111", ax_after="1112")
    assert report["wide_watch"] == dict(observation="coalesced_value_change", project_address="0x100fd",
                                         length=6, before_hex="000000000000", after_hex="000000111100",
                                         changed_offsets=[3, 4], hardware_bus_observed=False)
    assert all(check["status"] == "passed" for check in report["checks"])
    assert {item.name for item in target.iterdir()} == {"trace.json", "frame.png", "click.png", "receipt.json"}
    trace = json.loads((target / "trace.json").read_text())
    assert [e["project_address"] for e in trace["events"]] == ["0x10012", "0x10013"]
    assert trace["projection_counts"] == {"verified": 2}
    assert (target / "frame.png").read_bytes().startswith(b"\x89PNG")
    saved = json.loads((target / "receipt.json").read_text())
    assert saved["status"] == "passed"
    for key in ("checks", "pacing", "video_step", "mode13h", "counter_access", "substitution", "wide_watch", "artifacts"):
        assert saved[key] == report[key]


def test_ordinary_pacing_requires_explicit_fallback():
    debug = Mock()
    debug.run.return_value = dict(outcome="guest_time", fast_forward_requested=True,
                                  guest_stop_ns=750000000, until_ms=750, fast_forward_effective=False,
                                  acceleration=dict(method="ordinary", reason="missing_features"))
    receipt = _rust_dos_pacing(debug)
    assert receipt["fallback"] == "missing_features" and not receipt["batching_observed"]
    debug.run.return_value["fast_forward_effective"] = True
    with pytest.raises(RuntimeError, match="claims acceleration"):
        _rust_dos_pacing(debug)
    assert debug.run.call_count == 2


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
def test_failed_substitution_identifies_phase_without_exporting_a_trace(tmp_path, monkeypatch):
    def fail(debug):
        raise RuntimeError("injected substitution failure")

    monkeypatch.setattr("fdisbull.doctor._rust_dos_substitution", fail)
    target = tmp_path / "failed"
    report = doctor(backend="rust-dos", executable=os.environ["RUST_DOS_BIN"], output=target)
    assert report["status"] == "failed" and not report["native_state_restored"]
    assert report["checks"][-1] == dict(name="paused execute substitution", status="failed",
                                       error="RuntimeError: injected substitution failure")
    assert report["counter_access"] and "substitution" not in report
    assert report["artifacts"] == {} and {item.name for item in target.iterdir()} == {"receipt.json"}
