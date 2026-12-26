"""Durable Anchor Stones and ephemeral rewind history in two live sessions."""
import json
from hashlib import sha256

import pytest

from fdisbull.project import Project
from native_fixture import prepare_native_fixture
from rust_dos_script_cases import PROFILES, script_profile
from test_rust_dos_layers import machine


# MOV AX,1234h / MOV [0120h],AX / INC AX / MOV [0120h],AX / spin
IMAGE = bytes.fromhex("b83412 a32001 40 a32001 ebfe").ljust(0x22, bytes(1))
WORD = dict(address="1000:0120", length=2)
SAVED = (0x106, 0x1234, "3412")
PENDING = (0x107, 0x1235, "3412")
STORED = (0x10a, 0x1235, "3512")


def observed(d):
    regs = d.registers()
    return (int(regs["instruction_pointer"], 16),
            int(regs["general"]["eax"], 16) & 0xffff,
            d.memory(**WORD)["hex"])


def route(d, *steps):
    script = {"format": "fdisbull-script-1", "steps": list(steps)}
    if getattr(d, "backend_name", None) == "rust-dos":
        script["backend"] = "rust-dos"
    report = d.script(script=script, timeout_ms=40000)
    assert report["run"] == d.run_id and report["artifact"]
    assert report["ok"], report["error"]
    assert report["completed_steps"] == len(steps)
    assert [s["op"] for s in report["steps"]] == [s["op"] for s in steps]
    return report, [s["result"] for s in report["steps"]]


def fresh(d, profile):
    contexts = d.contexts()
    assert contexts["run"] == d.run_id and contexts["selected"] == "dos-cpu"
    assert d.context(contexts["selected"]) is d
    if profile != "dosbox":
        assert d.status()["cpu_mode"] == ("real" if profile.endswith("-real") else "v86")
        assert d.status()["capabilities"]["native_extensions"] is profile.startswith("native-")
    assert observed(d)[::2] == (0x100, "0000")
    _, (status,) = route(d, dict(op="rewind-status"))
    assert status["run"] == d.run_id and status["history"] is None
    assert status["invalid_reason"] == "not_started" and not status["active"]
    assert not status["valid"] and status["available_back"] == 0


@pytest.mark.parametrize("profile", PROFILES)
def test_script_trials_diverge_at_store_and_restore_baseline(tmp_path, profile):
    exe, options = script_profile(profile)
    with machine(tmp_path, IMAGE.hex()) as project:
        layer = project.debug_layer("Change AX", kind="ram", patches=[
            dict(address="1000:0101", expected_hex="3412", data_hex="7856")])["layer"]
        with project.debugger(exe, tmp_path / "game", **options) as d:
            if profile == "dosbox":
                # Settle VGA before the trial takes its entry checkpoint.
                prepare_native_fixture(d)
            fresh(d, profile)
            before = observed(d)
            d.breakpoint("1000:0106")
            controls = d.controls()
            script = dict(format="fdisbull-script-1", steps=[
                dict(op="run", expect="breakpoint", timeout_ms=10000),
                dict(op="memory", **WORD)])
            saved = d.save_experiment("First store", script=script, observations=[WORD])
            for stack in ([], [layer]):
                result = d.compare_experiment(saved["artifact"], layers=stack, timeout_ms=30000)
                assert result["ok"] and result["baseline_restored"], result["error"]
                diff = result["comparison"]
                assert diff["complete"] and diff["observed_difference"] is bool(stack)
                assert len(diff["memory"]) == len(stack)
                if stack:
                    assert diff["memory"][0]["baseline_hex"] == "3412"
                    assert diff["memory"][0]["layer_hex"] == "7856"
                assert observed(d) == before and d.layers()["active"] == []
                assert d.memory("1000:0101", length=2)["hex"] == "3412"
                current = d.controls()
                if profile == "dosbox":
                    # Restoring a DOSBox-X trial recreates the breakpoint.
                    old, = controls["breakpoints"]
                    new, = current["breakpoints"]
                    assert old["key"] != new["key"]
                    assert old["params"] == new["params"] and current["hooks"] == []
                else:
                    assert current == controls
            assert d.run(timeout_ms=10000)["outcome"] == "breakpoint"
            assert observed(d) == SAVED
    assert (tmp_path / "game" / "LOOP.COM").read_bytes() == IMAGE


@pytest.mark.parametrize("profile", PROFILES)
def test_script_anchor_history(tmp_path, profile):
    exe, options = script_profile(profile)
    game = tmp_path / "game"
    with machine(tmp_path, IMAGE.hex()) as project:
        with project.debugger(exe, game, **options) as d:
            first = d.run_id
            fresh(d, profile)
            route(d, dict(op="step", count=2))
            assert observed(d) == SAVED
            report, (stone, start, _, invalid) = route(
                d, {"op": "save-anchor-stone"}, dict(op="rewind-start", max_steps=2),
                dict(op="step", count=1), dict(op="rewind-status"))
            assert observed(d) == PENDING
            assert start["valid"] and start["history"] == invalid["history"]
            assert not invalid["valid"] and invalid["available_back"] == 0
            route(d, dict(op="step", count=1))
            assert observed(d) == STORED
            load = dict(op="load-anchor-stone", artifact=stone["artifact"])
            _, (loaded,) = route(d, load)
            assert loaded["artifact"] == stone["artifact"]
            assert observed(d) == SAVED
            _, (new, _, live) = route(d, dict(op="rewind-start", max_steps=2),
                                      dict(op="rewind-record", count=1), dict(op="rewind-status"))
            assert new["history"] == live["history"] != start["history"]
            assert live["active"] and live["valid"] and not live["survives_live_session"]
            assert live["available_back"] == live["captures_used"] == live["cursor"] == 1
            assert observed(d) == PENDING
        closed = d.rewind_status()
        assert not closed["active"] and not closed["valid"] and closed["available_back"] == 0
        assert closed["invalid_reason"] == "session_closed"
    with Project(tmp_path / "test.fdb") as project:
        dest = tmp_path / "report.json"
        saved = project.debug_export(report["artifact"], dest)
        assert sha256(dest.read_bytes()).hexdigest() == saved["sha256"]
        assert json.loads(dest.read_bytes()) == json.loads(json.dumps(
            {k: v for k, v in report.items() if k != "artifact"}))
        info = project.debug_anchor_stone_info(stone["artifact"])
        assert info["sha256"] == stone["sha256"]
        with project.debugger(exe, game, **options) as other:
            assert other.run_id != first
            fresh(other, profile)
            _, (loaded, status) = route(other, load, dict(op="rewind-status"))
            assert loaded["artifact"] == stone["artifact"]
            assert status["run"] == other.run_id and status["history"] is None
            assert status["invalid_reason"] == "not_started"
            assert observed(other) == SAVED
            route(other, dict(op="step", count=2))
            assert observed(other) == STORED
        for run in (first, other.run_id):
            rows = project.debug_artifacts(run=run)["artifacts"]
            assert [r["run"] for r in rows if r["id"] == stone["artifact"]] == (
                [first] if run == first else [])
    assert (game / "LOOP.COM").read_bytes() == IMAGE
