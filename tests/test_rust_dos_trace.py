"""Instruction evidence from stock Rust-DOS and authored DOS programs."""

from contextlib import nullcontext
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


def test_trace_recording_bounds_and_stop(mapped):
    for count in (True, 0, 10001):
        with pytest.raises(ValueError, match="count"):
            mapped.trace(count=count)
    mapped.probe.trace_start.assert_not_called()
    mapped.closed = False
    mapped.probe.request_budget.return_value = nullcontext()
    mapped.probe.step.return_value = dict(paused=True, reason="step")
    mapped.probe.trace_query.return_value = dict(entries=[entry(), entry()])
    with pytest.raises(RustDOSProbeError, match="invalid trace"):
        mapped.trace(count=1)
    mapped.probe.trace_stop.assert_called_once()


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
