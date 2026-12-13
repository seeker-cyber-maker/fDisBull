"""Instruction evidence from stock Rust-DOS and authored DOS programs."""

from contextlib import nullcontext
from unittest.mock import Mock
import json
import os
import struct

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_probe import RustDOSProbeError
from test_rust_dos_mapping import _project, mapped_fixture as mapped_fixture


native = pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")


def read_trace(project, artifact):
    row = project.db.execute("SELECT data FROM debug_artifacts WHERE id=?", (artifact,)).fetchone()
    return json.loads(bytes(row["data"]))


@native
@pytest.mark.parametrize("real_mode", [False, True])
def test_pending_boundary_never_becomes_a_native_fetch_or_branch_edge(tmp_path, real_mode):
    with _project(tmp_path, False) as project:
        database = project.path
        with project.debugger(os.environ["RUST_DOS_BIN"], tmp_path, backend="rust-dos",
                              real_mode=real_mode) as session:
            first = session.status()
            single = session.trace(count=1, view="before-last")
            after = session.status()
            assert all(after[k] == first[k] for k in ("icount", "state_seq", "stop_seq", "cs_ip", "trace"))
            row = read_trace(project, single["artifact"])
            assert row["complete"] and not row["events"] and row["execution"] is None
            assert row["pending"]["project_address"] == "0x10100" and row["pending"]["native_fetch"] is False
            trace = session.trace(count=3, view="before-last")
            assert trace["metadata"]["trace_window"]["observed_count"] == 3
            assert session.status()["icount"] == first["icount"] + 2
    with Project(database) as reopened:
        result = read_trace(reopened, trace["artifact"])
        assert result["native_trace"]["count"] == result["requested_count"] == 2
        assert result["trace_window"]["requested_count"] == 3
        assert result["events"][-1]["branch"]["next_fetch"] == "unknown"
        pending = result["pending"]
        assert not pending["native_fetch"] and pending["project_address"] == "0x10100"
        assert pending["observation"]["instruction_completed"] is False
        pc = dict(kind="pc-range", space="project", start=0x10100, end=0x10101)
        assert reopened.event_trace_query(trace["artifact"], predicate=pc)["matched_count"] == 1


@native
def test_pending_position_outside_project_retains_incomplete_prefix(tmp_path):
    path = tmp_path / "PSP.COM"
    path.write_bytes(bytes.fromhex("e9 fd fe"))
    with Project.create(tmp_path / "psp.fdb", path, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], tmp_path, backend="rust-dos") as session:
            trace = session.trace(count=2, view="before-last")
            assert not trace["metadata"]["complete"]
            result = read_trace(project, trace["artifact"])
            assert len(result["events"]) == 1 and result["pending"] is None
            assert result["trace_window"]["pending_instruction_completed"] is None
            assert session.registers()["ip"] == "0000"


@native
def test_before_last_view_refuses_foreign_trace_without_stepping(tmp_path):
    with _project(tmp_path, False) as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], tmp_path, backend="rust-dos") as session:
            before = session.status()
            session.probe.trace_start(count=4)
            try:
                with pytest.raises(RustDOSProbeError, match="Existing native trace"):
                    session.trace(count=1, view="before-last")
                assert session.status()["trace"]["remaining"] == 4
                assert session.status()["icount"] == before["icount"]
            finally:
                session.probe.trace_stop()


@native
@pytest.mark.parametrize("drift", ["registers", "icount"])
def test_before_last_rejects_changed_reply_and_discontinuous_page(tmp_path, monkeypatch, drift):
    with _project(tmp_path, False) as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], tmp_path, backend="rust-dos") as session:
            collect = session._record_fetches

            def changed(*args, **kwargs):
                step, raw = collect(*args, **kwargs)
                if drift == "registers":
                    step["registers"]["eax"] = "BAD0CAFE"
                else:
                    raw["entries"][0]["icount"] += 1
                return step, raw

            monkeypatch.setattr(session, "_record_fetches", changed)
            with pytest.raises(RustDOSProbeError, match="different stopped CPU|Nonconsecutive"):
                session.trace(count=3, view="before-last")
            assert session.status()["paused"] and not session.status()["trace"]["active"]
            assert not [a for a in project.debug_artifacts()["artifacts"] if a["kind"] == "trace"]


@native
@pytest.mark.parametrize("mz", [False, True], ids=["com", "mz"])
def test_project_trace_and_modified_instruction(tmp_path, mz):
    with _project(tmp_path, mz) as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], tmp_path, backend="rust-dos") as session:
            cs = int(session.registers()["cs"], 16)
            pc = "0x10010" if mz else "0x10100"
            expected = b"\xb8" + struct.pack("<H", cs - 1) if mz else b"\x90"
            trace = session.trace(count=3)
            assert trace["metadata"]["projection_counts"] == {"verified": 3}
            first, jump, last = read_trace(project, trace["artifact"])["events"]
            assert first["project_address"] == pc
            assert first["project_segmented_address"] == ("1001:0000" if mz else "1000:0100")
            assert first["expected_runtime_bytes"] == first["execution_bytes"] == expected.hex()
            assert first["identity"]["project_address"] == pc
            assert first["observation"]["instruction_completed"] is None
            assert first["asm"] and first["eflags"] and first["static_bytes_verified"]
            assert jump["branch"]["next_fetch"] == "target"
            if mz:
                assert last["branch"]["next_fetch"] == "unknown"
            # Replace the first byte at the current PC (a JMP) with INC AX.
            branch_pc = jump["project_address"]
            session.write_memory(branch_pc, "40", expected_hex="eb")
            edited = session.trace(count=1)
            assert edited["metadata"]["projection_counts"] == {"modified": 1}
    with Project(tmp_path / "test.fdb") as reopened:
        result = read_trace(reopened, edited["artifact"])
        event, = result["events"]
        assert event["project_address"] == branch_pc
        assert not event["static_bytes_verified"]
        assert event["execution_bytes"] == "40" and event["expected_runtime_bytes"] == "eb"
        assert result["observation_contract"]["backend"] == "rust-dos"


@native
def test_native_branch_outcomes_and_max_count(tmp_path):
    path = tmp_path / "BRANCH.COM"
    # MOV CX,2 / DEC CX / JNZ back to DEC / JMP self
    path.write_bytes(bytes.fromhex("b90200 49 75fd ebfe"))
    with Project.create(tmp_path / "branch.fdb", path, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], tmp_path, backend="rust-dos") as session:
            trace = session.trace(count=10000)
            assert trace["metadata"]["complete"]
            assert trace["metadata"]["event_count"] == 10000
            events = read_trace(project, trace["artifact"])["events"]
            assert events[2]["branch"]["next_fetch"] == "target"
            assert events[4]["branch"]["next_fetch"] == "fallthrough"
            assert events[-1]["branch"]["next_fetch"] == "unknown"
            assert session.registers()["ip"] == "0106"


def entry(**changes):
    return dict(dict(cs="0500", ip="0100", eip="00000100", code32=False,
                     eflags="00023202", bytes="90", icount=1), **changes)


@pytest.mark.parametrize("changes", [
    dict(cs="F000"), dict(code32=True), dict(eflags="00003202"),
    dict(eip="00010100"), dict(eflags=None), dict(ip="0102", eip="00000102", bytes="EB FE"),
    dict(bytes="E8"), dict(bytes="bad hex"),
])
def test_do_not_attribute_unqualified_or_outside_fetch(mapped, changes):
    row = entry(**changes)
    assert mapped._project_trace_entry(row, None) not in ("verified", "modified")
    assert row["project_address"] is row["identity"]["project_address"] is None
    assert not row["static_bytes_verified"]


def test_no_branch_inference_across_gaps_or_different_segments(mapped):
    for following in (None, entry(icount=3), entry(icount=2, cs="F000")):
        row = entry(ip="0101", eip="00000101", bytes="EB FD")
        assert mapped._project_trace_entry(row, following) == "verified"
        assert row["branch"]["next_fetch"] == "unknown"


@pytest.fixture
def recorder(mapped):
    mapped.closed = False
    mapped._close_after_error = Mock()
    probe = mapped.probe
    probe._request_deadline = None
    probe.request_budget.return_value = nullcontext()
    probe.status.return_value = dict(paused=True, state_seq=10, stop_seq=9,
                                     trace=dict(active=False, enabled=False, total_recorded=6))
    probe._json_request.return_value = dict(active=True, enabled=True, entries=0, remaining=1,
                                            total_recorded=6, state_seq=10, stop_seq=9)
    probe.step.return_value = dict(paused=True, reason="step", state_seq=12, stop_seq=11)
    probe.trace_query.return_value = dict(entries=[entry()], count=1, next=7, state_seq=12, stop_seq=11)
    probe.trace_stop.return_value = dict(active=False, enabled=False, entries=1, total_recorded=7,
                                          state_seq=12, stop_seq=11)
    return mapped


def test_trace_recording_bounds_and_stop(recorder):
    for count in (True, 0, 10001):
        with pytest.raises(ValueError, match="count"):
            recorder.trace(count=count)
    probe = recorder.probe
    probe._json_request.assert_not_called()
    probe.trace_query.return_value["entries"].append(entry())
    with pytest.raises(RustDOSProbeError, match="invalid trace"):
        recorder.trace(count=1)
    assert probe._json_request.call_args.kwargs["if_state_seq"] == 10
    assert probe.step.call_args.kwargs["if_state_seq"] == 10
    probe.trace_stop.assert_called_once()


@pytest.mark.parametrize("failure", ["lost", "stop_seq", "state_seq", "remaining", "total_recorded"])
def test_trace_arm_uncertain_cancels_before_step(recorder, failure):
    probe = recorder.probe
    if failure == "lost":
        probe._json_request.side_effect = RustDOSProbeError("lost arm reply")
    else:
        probe._json_request.return_value[failure] += 1
    with pytest.raises(RustDOSProbeError, match="arm"):
        recorder.trace(count=1)
    probe.step.assert_not_called()
    probe.trace_stop.assert_called_once()
    recorder._close_after_error.assert_not_called()


def test_trace_cancel_failure_preserves_original_exception(recorder):
    probe = recorder.probe
    probe.trace_query.side_effect = KeyboardInterrupt()
    probe.trace_stop.side_effect = TimeoutError("lost stop reply")
    with pytest.raises(KeyboardInterrupt) as interrupted:
        recorder.trace(count=1)
    assert "lost stop reply" in interrupted.value.__notes__[0]
    recorder._close_after_error.assert_called_once()


def test_trace_unconfirmed_cancel_closes(recorder):
    recorder.probe.trace_stop.return_value["enabled"] = True
    with pytest.raises(RustDOSProbeError, match="cancellation"):
        recorder.trace(count=1)
    recorder._close_after_error.assert_called_once()


@pytest.mark.parametrize("field", ["state_seq", "stop_seq", "next"])
@pytest.mark.parametrize("missing", [False, True])
def test_trace_rejects_foreign_page(recorder, field, missing):
    if missing:
        del recorder.probe.trace_query.return_value[field]
    else:
        recorder.probe.trace_query.return_value[field] += 1
    with pytest.raises(RustDOSProbeError, match="different stop"):
        recorder.trace(count=1)
    recorder.probe.trace_stop.assert_called_once()


@native
def test_foreign_recorder_and_lost_query_reply(tmp_path, monkeypatch):
    with _project(tmp_path, False) as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], tmp_path, backend="rust-dos") as session:
            probe = session.probe
            probe.trace_start(count=3)
            try:
                with pytest.raises(RustDOSProbeError, match="Existing native trace"):
                    session.trace(count=1)
                assert session._raw_status()["trace"]["remaining"] == 3
            finally:
                probe.trace_stop()

            def lost_query(**kwargs):
                assert probe._request_deadline is not None
                raise TimeoutError("query failed")

            with monkeypatch.context() as patch:
                patch.setattr(probe, "trace_query", lost_query)
                with pytest.raises(TimeoutError, match="query failed"):
                    session.trace(count=1)
            status = session._raw_status()
            assert status["paused"] and not status["trace"]["enabled"]
            assert probe._request_deadline is None
            assert session.trace(count=1)["metadata"]["complete"]


@native
def test_jump_into_psp_is_not_project_code(tmp_path):
    path = tmp_path / "PSP.COM"
    path.write_bytes(bytes.fromhex("e9 fd fe"))  # 0103h - 103h = PSP:0000 (INT 20h)
    with Project.create(tmp_path / "psp.fdb", path, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], tmp_path, backend="rust-dos") as session:
            trace = session.trace(count=512)
            result = read_trace(project, trace["artifact"])
            assert not result["complete"]
            jump, psp, *rest = result["events"]
            assert jump["branch"]["next_fetch"] == "target"
            assert psp["ip"] == "0000" and psp["bytes"] == "CD 20"
            assert psp["projection"] == "outside-or-unmapped"
            assert all(event["project_address"] is None for event in (psp, *rest))
