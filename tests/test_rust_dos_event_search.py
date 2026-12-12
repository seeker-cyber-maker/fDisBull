"""Native Rust-DOS event search survives restart without a guest."""
import os

import pytest

from fdisbull.project import Project
from test_rust_dos_history import session_server_fixture as session_server_fixture


native = pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")


@pytest.mark.parametrize("deterministic", [False, True])
def test_old_trace_contracts_preserve_the_original_timing_and_fetch_limits(deterministic):
    from fdisbull.debug_semantics import contract
    from fdisbull.rust_dos_trace import _known_trace_contract

    timed, polled = "rust-dos-deterministic-v1", "rust-dos-debug-v1"
    profile, wrong = (timed, polled) if deterministic else (polled, timed)
    previous = dict(format="fdisbull-debug-semantics-1", backend="rust-dos", native_hooks_available=False,
                    execution_breakpoint_stage="before-instruction",
                    watchpoint_stage="observed value change, instruction completion unknown",
                    trace_registers_stage="before-instruction",
                    trace_completion="observed instruction bytes and registers, completion unknown",
                    timing=("native guest millisecond boundaries, measured elapsed time, no acceleration"
                            if deterministic else "polled emulated time with bounded host wait, no acceleration"),
                    address_context="static DOS addresses use the program entry displacement",
                    guest_exit_reporting="program_exit stops include child programs, guest_exit returns to the shell")
    hooks = dict(previous, native_hooks_available=True, hook_dispatch="paused_rpc",
                 instruction_access_stage="checked scalar operand, native fetch and post-step readback")
    for value in (previous, hooks, contract("rust-dos", deterministic=deterministic)):
        original = value.copy()
        assert _known_trace_contract(value, profile) and _known_trace_contract(value, profile + "-real")
        assert value == original and not _known_trace_contract(value, wrong)
        assert not _known_trace_contract(dict(value, trace_completion="retired"), profile)
        assert not _known_trace_contract(dict(value, native_hooks_available=int(value["native_hooks_available"])), profile)
        assert not _known_trace_contract(dict(value, extra_key=False), profile)


@native
@pytest.mark.parametrize("deterministic", [False, True])
@pytest.mark.parametrize("real_mode", [False, True])
def test_native_event_search_restart(tmp_path, deterministic, real_mode):
    path = tmp_path / "BRANCH.COM"
    path.write_bytes(bytes.fromhex("b90200 49 75fd ebfe"))
    database = tmp_path / "branch.fdb"
    with Project.create(database, path, image="com", load_segment=0x1000) as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], tmp_path, backend="rust-dos",
                              deterministic=deterministic, real_mode=real_mode) as session:
            trace = session.trace(count=6)["artifact"]
            session.write_memory("1000:0106", "90", expected_hex="eb")
            edited = session.trace(count=1)["artifact"]
    with Project(database) as project:
        pc = dict(kind="pc-range", space="project", start=0x10104, end=0x10105)
        result = project.event_trace_query(trace, predicate=pc)
        assert result["matched_count"] == 2
        assert [r["observation"]["branch"]["next_fetch"] for r in result["rows"]] == ["target", "fallthrough"]
        assert [r["registers"]["ecx"] for r in result["rows"]] == [1, 0]
        search = project.event_search_start(trace, predicate=pc)["artifact"]
        changed = project.event_trace_query(edited, predicate=dict(pc, start=0x10106, end=0x10107))
        assert changed["unknown_count"] == 1 and not changed["rows"]
        assert project.event_search_start(edited)["results"]["candidate_count"] == 0
    with Project(database) as project:
        result = project.event_search_results(search)
        assert result["candidate_count"] == 1 and result["rows"][0]["hit_count"] == 2


@native
def test_outside_fetch_and_partial_window(tmp_path):
    path = tmp_path / "PSP.COM"
    path.write_bytes(bytes.fromhex("e9 fd fe"))
    with Project.create(tmp_path / "psp.fdb", path, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], tmp_path, backend="rust-dos") as session:
            trace = session.trace(count=512)["artifact"]
        result = project.event_trace_query(trace, predicate=dict(kind="nonsequential"))
        assert not result["complete"]
        assert result["rows"][0]["pc"]["offset"] == 0
        assert result["rows"][0]["pc"]["project"] is result["rows"][0]["site"] is None
        with pytest.raises(ValueError, match="closed bounded"):
            project.event_search_start(trace)


@native
def test_native_mz_relocation_and_inconsistent_projection(tmp_path):
    import json
    from test_rust_dos_mapping import _project
    from test_rust_dos_trace import read_trace

    with _project(tmp_path, True) as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], tmp_path, backend="rust-dos") as session:
            trace = session.trace(count=3)["artifact"]
        result = project.event_trace_query(trace, predicate=dict(kind="mnemonic", equals="mov"))
        event, = result["rows"]
        assert event["site"]["address"] == 0x10010
        assert event["site"]["context"] == "real:1001"
        doc = read_trace(project, trace)
        doc["events"][0]["bytes"] = "B8 FF FF"
        with project.transaction(True):
            forged = project._debug_artifact(doc["run"], "forged.json", "trace",
                                             json.dumps(doc).encode(), {})["artifact"]
        with pytest.raises(ValueError, match="projection differs"):
            project.event_search_start(forged)


def test_fixture_mode_change_after_verified_site(tmp_path, fixture_server, monkeypatch):
    path = tmp_path / "LOOP.COM"
    path.write_bytes(bytes.fromhex("ebfe"))
    with Project.create(tmp_path / "loop.fdb", path, image="com") as project:
        with project.debugger(fixture_server, tmp_path, backend="rust-dos") as session:
            registers = dict.fromkeys(("eax", "ebx", "ecx", "edx", "esi", "edi", "ebp", "esp"), "00000000")
            registers.update(dict.fromkeys(("ds", "es", "ss", "fs", "gs"), "1000"))
            first = dict(registers, cs="1000", ip="0100", eip="00000100", code32=False,
                         bytes="EB FE", eflags="00023202", icount=1)
            # Identical bytes and PC, but a selector without EFLAGS.VM is not a paragraph.
            second = dict(first, eflags="00003202", icount=2)
            query = session.probe.trace_query
            monkeypatch.setattr(session.probe, "trace_query", lambda **kw: dict(
                query(**kw), entries=[first, second]))
            trace = session.trace(count=2)["artifact"]
        rows = project.event_search_start(trace)["results"]["rows"]
        assert len(rows) == 1 and rows[0]["hit_count"] == 1
        result = project.event_trace_query(trace, predicate=dict(kind="register", register="ax", equals=0))
        assert result["rows"][1]["site"] is None
        assert result["rows"][1]["pc"]["project"] is None


@native
def test_real_mode_trace_requires_corresponding_stopped_cpu(tmp_path):
    import json
    from test_rust_dos_trace import read_trace

    game = tmp_path / "game"
    game.mkdir()
    path = game / "LOOP.COM"
    path.write_bytes(bytes.fromhex("40 ebfd"))
    with Project.create(tmp_path / "real.fdb", path, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos",
                              deterministic=True, real_mode=True) as session:
            trace = session.trace(count=3)["artifact"]
        doc = read_trace(project, trace)
        assert doc["native_trace"]["collection"] == "single-step-pages"
        assert doc["projection_counts"] == {"verified": 3}
        assert [event["cpu_mode"] for event in doc["events"]] == ["real"] * 3
        assert [event["real_boundary"]["icount"] for event in doc["events"]] == [0, 1, 2]
        for field, bad in [("base", "00001000"), ("cr0", "00000011"), ("mode", "protected"),
                           ("limit", "FFFFFFFF"), ("code32", True), ("icount", 12), ("registers", {})]:
            wrong = read_trace(project, trace)
            wrong["events"][0]["real_boundary"][field] = bad
            with project.transaction(True):
                forged = project._debug_artifact(doc["run"], "wrong.json", "trace",
                                                 json.dumps(wrong).encode(), {})["artifact"]
            with pytest.raises(ValueError, match="projection differs"):
                project.event_search_start(forged)
