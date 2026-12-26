"""Public DOS script operations over authored counter and DESQview COMs."""
from hashlib import sha256
import json

import pytest

from fdisbull.project import Project
from rust_dos_script_cases import PROFILES, launch
from test_rust_dos_layers import machine, write_probe
from test_rust_dos_search import PROGRAM


COUNTER = dict(address="1000:0106", length=3)


def route(d, *steps, refusal=None):
    script = {"format": "fdisbull-script-1", "steps": list(steps)}
    if getattr(d, "backend_name", None) == "rust-dos":
        script["backend"] = "rust-dos"
    report = d.script(script=script, timeout_ms=40000)
    assert report["run"] == d.run_id and report["artifact"]
    # Verify durable evidence even for rejected dispatches. Keep exports
    # outside the mounted directory so they cannot change anchor manifests.
    for key, expected in (("script_artifact", script),
                          ("artifact", {k: v for k, v in report.items() if k != "artifact"})):
        destination = d.project.path.parent / (report[key] + ".json")
        saved = d.project.debug_export(report[key], destination)
        raw = destination.read_bytes()
        assert sha256(raw).hexdigest() == saved["sha256"]
        assert json.loads(raw) == json.loads(json.dumps(expected, allow_nan=False))
        if key == "script_artifact":
            assert saved["sha256"] == report["script_sha256"]
    if refusal:
        assert not report["ok"] and report["completed_steps"] == 0, report.get("error")
        assert report["error"]["op"] == steps[0]["op"] and refusal in report["error"]["message"]
        assert not d.closed and len(report["steps"]) == 1
        return
    assert report["ok"], report["error"]
    assert report["completed_steps"] == len(steps)
    assert [item["op"] for item in report["steps"]] == [step["op"] for step in steps]
    return [item["result"] for item in report["steps"]]


def observed(d):
    return int(d.registers()["instruction_pointer"], 16), d.memory(**COUNTER)["hex"]


@pytest.fixture(params=PROFILES)
def counter(tmp_path, request):
    with machine(tmp_path, PROGRAM.hex()) as project:
        with launch(project, tmp_path / "game", request.param) as d:
            assert observed(d) == (0x100, "070707")
            if request.param != "dosbox":
                assert d.status()["cpu_mode"] == ("real" if request.param.endswith("-real") else "v86")
                assert d.status()["capabilities"]["native_extensions"] is request.param.startswith("native-")
            yield d
    assert (tmp_path / "game" / "LOOP.COM").read_bytes() == PROGRAM


def test_script_binding_witness_and_guarded_edit(counter):
    d = counter
    address = d.runtime_load * 16 + 0x106
    bound, before, write, after = route(
        d,
        {"op": "bind-runtime-memory", "name": "counter", "address": address, "length": 3,
         "expected_hex": "07", "provenance": "authored counter sentinel", "as": "bound"},
        {"op": "runtime-memory", "binding": "$bound.id", "length": 3},
        {"op": "write-runtime-memory", "binding": "counter", "offset": 2,
         "expected_hex": "07", "data_hex": "54"},
        {"op": "runtime-memory", "binding": "$bound.id", "length": 3},
    )
    assert bound["witness_hex"] == "07" and bound["identity"]["run"] == d.run_id
    assert before["hex"] == "070707" and after["hex"] == "070754"
    assert write["verified"] and not write["binding_invalidated"] and not write["state_restore_used"]
    assert observed(d) == (0x100, "070754")
    route(d, dict(op="write-runtime-memory", binding="counter", offset=2, expected_hex="07", data_hex="00"),
          dict(op="step"), refusal="expected bytes")
    assert observed(d) == (0x100, "070754")


def test_script_snapshot_single_use_and_finite_rule(counter):
    d = counter
    address = d.runtime_load * 16 + 0x106
    snap, = route(d, dict(op="memory-snapshot", address=address, length=3, task_id="counter-main"))
    assert snap["sha256"] == sha256(b"\x07" * 3).hexdigest()
    search = d.project.memory_search_start(snap["artifact"], mode="equal", value=7)
    assert search["results"]["candidate_count"] == 3
    plan = d.project.memory_edit_plan(search["artifact"], offset=2, value=84)["artifact"]
    receipt, = route(d, dict(op="memory-apply", plan=plan))
    assert receipt["applied"] and receipt["verified"] and receipt["after_hex"] == "54"
    assert observed(d) == (0x100, "070754")
    route(d, dict(op="memory-apply", plan=plan), dict(op="step"), refusal="already dispatched")
    assert observed(d) == (0x100, "070754")
    rule = d.project.memory_rule_create(search["artifact"], offset=1, value=99,
                                        condition="equal", compare_value=8, max_applications=1)["artifact"]
    first, run, last = route(d, dict(op="memory-rule-tick", rule=rule),
                             dict(op="memory-rule-run", rule=rule, ticks=4, interval_ms=2),
                             dict(op="memory-rule-tick", rule=rule))
    assert first["tick_executed"] and not first["applied"] and first["observed_value"] == 7
    assert run["outcome"] == "rule_exhausted" and not run["complete"] and run["completed_ticks"] == 2
    assert [row["applied"] for row in run["recent_ticks"]] == [False, True]
    assert run["progress"]["last"]["write_receipt"]["verified"]
    assert not last["tick_executed"] and not last["applied"]
    progress = d.project.memory_rule_info(rule)["progress"]
    assert (progress["ticks"], progress["attempts"], progress["applications"]) == (3, 1, 1)
    assert observed(d) == (0x104, "076354")


def test_script_delta_capture_limit_and_anchor_recovery(counter):
    d = counter
    start, record, status = route(d, dict(op="delta-start", ranges=[COUNTER], max_steps=1),
                                  dict(op="delta-record", count=1), dict(op="delta-status"))
    assert status["valid"] and status["captures_used"] == status["cursor"] == 1
    assert not status["devices_restored"] and not status["disk_restore"]
    assert record["recorded_count"] == 1 and record["records"][0]["changed_bytes"] == 1
    assert observed(d) == (0x104, "070807")
    route(d, dict(op="delta-record"), refusal="budget")
    assert observed(d) == (0x104, "070807")
    rewind, frozen = route(d, dict(op="delta-rewind"), dict(op="delta-status"))
    assert not rewind["execution_allowed"] and frozen["frozen"]
    assert observed(d) == (0x100, "070707")
    recovered, = route(d, dict(op="delta-recover"))
    assert recovered["full_native_anchor_loaded"]
    assert recovered["anchor"]["artifact"] == start["anchor"]["artifact"]
    assert observed(d) == (0x100, "070707")


def test_script_rewind_capture_limit_and_restore(counter):
    d = counter
    _, recorded = route(d, dict(op="rewind-start", max_steps=1), dict(op="rewind-record", count=1))
    assert recorded["recorded_count"] == recorded["cursor"] == 1
    assert recorded["history"]["captures_used"] == 1
    assert observed(d) == (0x104, "070807")
    route(d, dict(op="rewind-record"), refusal="budget")
    assert observed(d) == (0x104, "070807")
    restored, = route(d, dict(op="rewind"))
    assert restored["cursor"] == 0
    assert restored["target_checkpoint"] == recorded["records"][0]["checkpoint"]
    assert observed(d) == (0x100, "070707")


@pytest.mark.parametrize("profile", PROFILES)
def test_script_desqview_verified_helper_absence(tmp_path, profile):
    game = tmp_path / "game"
    game.mkdir()
    path = game / "FDVAPI.COM"
    helper = write_probe(path, mode="breakpoint", yields=3, nonce="ab" * 16)
    digest = sha256(path.read_bytes()).hexdigest()
    ready = helper["report"]["ready_com_offset"]
    with Project.create(tmp_path / "helper.fdb", path, image="com") as project:
        project.analyze(max_instructions=512)
        with launch(project, tmp_path / "game", profile) as d:
            base = d.runtime_load * 16
            d.breakpoint(f"1000:{ready:04x}")
            assert d.run(guest_ms=500, timeout_ms=10000)["outcome"] == "breakpoint"
            assert int(d.registers()["instruction_pointer"], 16) == ready
            params = dict(op="desqview-observe", address=base + helper["report"]["com_offset"], probe_base=base)
            result, = route(d, dict(params, expected_nonce="ab" * 16))
            assert result["helper"]["verified_at_ready_stop"]
            assert result["helper"]["program_sha256"] == digest
            assert result["parsed"]["status"] == "absent"
            assert result["scheduler_qualification"] == "not_established_by_report"
            route(d, dict(params, expected_nonce="cd" * 16), dict(op="step"), refusal="nonce")
            assert int(d.registers()["instruction_pointer"], 16) == ready
    assert sha256(path.read_bytes()).hexdigest() == digest
