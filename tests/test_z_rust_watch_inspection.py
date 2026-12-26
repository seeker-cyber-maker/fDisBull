"""An edited SUM.EXE watch hit must stay available for explicit cancellation."""

import json
import os

import pytest

from fdisbull.project import Project
from fdisbull.z_controller import ZController
from test_rust_dos_le_synthetic import CODE, DATA, _entry_selector
from test_z_rust_le_near import _counter
from test_z_rust_near_live import clock, cpu, ok, read


WATCH = "native-capture-watch"


@pytest.mark.parametrize("deterministic", [False, True], ids=["ordinary", "fixed"])
@pytest.mark.parametrize("dpmi", [False, True], ids=["real", "dpmi"])
@pytest.mark.parametrize("edited,execute", [
    pytest.param(False, False, id="clean-inspection"),
    pytest.param(True, False, id="edited-inspection"),
    pytest.param(True, True, id="edited-execution"),
])
def test_le_watch_finish_after_counter_edit(tmp_path, deterministic, dpmi, edited, execute):
    executable = os.environ.get("FDISBULL_NATIVE_RUST_DOS_BIN")
    if not executable:
        pytest.skip("requires FDISBULL_NATIVE_RUST_DOS_BIN")
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "SUM.EXE"
    original = _counter(dpmi=dpmi)
    binary.write_bytes(original)
    db = tmp_path / "sum.fdb"
    with Project.create(db, binary, image="le") as project:
        project.analyze()
    actions = tmp_path / "actions.py"
    actions.write_text("ACTIONS = {}\n")
    options = dict(backend="rust-dos", real_mode=not dpmi, native_extensions=True,
                   deterministic=deterministic)
    with ZController.open(db, executable, game, actions, debugger_options=options) as z:
        d = z.ctx.d
        assert d.status()["cpu_mode"] == ("v86" if dpmi else "real")
        entry = d.le_entry(guest_ms=250, slice_ms=50)
        selector = _entry_selector(entry, dpmi)
        assert entry["placement"]["evidence"]["fixups_checked"] == 2
        # The stack is ready after ADD ESP. Let the guest itself run MOV EAX,3
        # and reach the first E8 only after both points have been installed.
        assert d.step(5, timeout_ms=10000)["steps"] == 5
        assert d.registers()["project_address"] == "0x1000f"
        sites = [CODE + 20, CODE + 26]
        armed = ok(z, WATCH, op="arm", name="first", callsites=sites, code_selector=selector,
                   argument_registers=["eax", "edi"], argument_bytes=16, timeout_ms=45000)
        points = {p["callsite"]: p["breakpoint_id"] for p in armed["breakpoints"]}
        assert sorted(points) == sites and not armed["candidate_hit"]
        run = ok(z, "run", guest_ms=80, fast_forward=False, stop_on_hook=True)
        assert run["outcome"] == "breakpoint"
        hit = ok(z, WATCH, op="status")
        assert hit["candidate_hit"] and hit["hit_callsite"] == sites[0]
        initial = clock(z)
        assert initial["stop"]["reason"] == "breakpoint"
        assert initial["stop"]["breakpoint"] == points[sites[0]]
        assert initial["state_seq"] == initial["stop_seq"]
        assert d.registers()["project_address"] == "0x10014"
        registers = cpu(z)
        if edited:
            change = d.write_memory(0x20000, "20", expected_hex="10")
            assert change["state_seq"] > initial["state_seq"]
        expected = bytes([32 if edited else 16]) + bytes(15)
        assert read(z, DATA, 16) == expected and d.memory(0x20000, length=16)["hex"] == expected.hex()
        before = clock(z)
        assert before["stop"] == initial["stop"] and cpu(z) == registers
        assert before["state_seq"] == (change["state_seq"] if edited else initial["state_seq"])
        assert d._native_control_ids() == set(points.values())
        report = z.ctx.root / "first.json"
        assert not report.exists() and not z.ctx._work_queue().snapshot()["facts"]

        reply = z.handle(dict(verb=WATCH, params=dict(op="finish", execute=execute, output=report.name)))
        state = ok(z, WATCH, op="status")
        remaining = d._native_control_ids()
        if edited:
            cancelled = ok(z, WATCH, op="cancel")
            assert cancelled["phase"] == "cancelled" and not cancelled["breakpoints"]
        assert not d._native_control_ids()
        after, final_cpu = clock(z), cpu(z)
        data = read(z, DATA, 16)
        facts = z.ctx._work_queue().snapshot()["facts"]
        contracts = z.ctx.state.get("native_call_contracts", {})
        assert "native_capture_pending" not in z.ctx.state

    assert binary.read_bytes() == original
    with Project(db) as project:
        events = project.debug_events(d.run_id)["events"]
        close, = (e["evidence"] for e in events if e["operation"] == "close")
        assert close["process_reaped"] is True

    if edited:
        assert not reply["ok"], reply
        assert not report.exists() and not contracts and not facts, (reply, list(contracts), facts)
        assert state["phase"] == "armed" and state["breakpoints"] == armed["breakpoints"]
        assert remaining == set(points.values())
    else:
        assert reply["ok"], reply
        assert state["phase"] == "finished" and not remaining and not state["breakpoints"]
        capture = reply["result"]["capture"]
        assert capture["status"] == "inputs_observed" and capture["callsite"] == sites[0]
        assert [row["value"] for row in capture["arguments"]] == [3, DATA]
        assert json.loads(report.read_text()) == contracts["first"]
        assert set(facts) == {"native-entry:first"}
        assert facts["native-entry:first"]["evidence"] == str(report)
    assert after == before and final_cpu == registers and data == expected
