"""Persistent Rust-DOS scalar searches over an authored COM counter."""

import os

import pytest

from fdisbull.project import Project
from test_rust_dos_history import session_server_fixture as session_server_fixture


PROGRAM = bytes.fromhex("fe060701 ebfe 070707")  # inc byte [107h], spin, three counters


def capture(session, start):
    return session.memory_snapshot(start, length=3, task_id="counter-main")["artifact"]


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
def test_native_counter_search(tmp_path):
    binary = tmp_path / "INC.COM"
    binary.write_bytes(PROGRAM)
    database = tmp_path / "test.fdb"
    with Project.create(database, binary, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], tmp_path, backend="rust-dos") as session:
            start = int(session.registers()["ds"], 16) * 16 + 0x106
            first = capture(session, start)
            initial = project.memory_search_start(first, mode="equal", value=7)
            assert initial["results"]["candidate_count"] == 3
            stale = project.memory_edit_plan(initial["artifact"], offset=1, value=99)
            session.step()
            with pytest.raises(ValueError, match="expected bytes changed"):
                session.memory_apply(stale["artifact"])
            second = capture(session, start)
            search = project.memory_search_refine(initial["artifact"], second, mode="increased")["artifact"]
            plan = project.memory_edit_plan(search, offset=1, value=99)["artifact"]
            assert session.memory_apply(plan)["verified"]
            assert session.memory(f"lin:{start:x}", length=3)["hex"] == "076307"
            with pytest.raises(ValueError, match="already dispatched"):
                session.memory_apply(plan)
    assert binary.read_bytes() == PROGRAM
    with Project(database) as project:
        assert project.memory_snapshot_info(second)["backend"] == "rust-dos"
        result = project.memory_search_results(search)
        assert result["candidate_count"] == 1
        row, = result["rows"]
        assert (row["address"], row["previous_value"], row["value"]) == (hex(start + 1), 7, 8)


@pytest.fixture
def counter(tmp_path, fixture_server):
    binary = tmp_path / "INC.COM"
    binary.write_bytes(PROGRAM)
    with Project.create(tmp_path / "test.fdb", binary, image="com") as project:
        with project.debugger(fixture_server, tmp_path, backend="rust-dos") as session:
            yield session


def test_refuse_unqualified_search(counter, monkeypatch):
    for start, space in ((0x4ff, "linear"), (0x9ffff, "linear"), (0x600, "physical")):
        with pytest.raises(ValueError, match="conventional"):
            counter.memory_snapshot(start, length=2, task_id="test", space=space)
    with pytest.raises(ValueError, match="task_id"):
        counter.memory_snapshot(0x600, length=2)
    registers = counter.probe.registers
    for cr0 in (None, "80000011"):
        monkeypatch.setattr(counter.probe, "registers", lambda: dict(registers(), cr0=cr0))
        with pytest.raises(ValueError, match="unpaged"):
            capture(counter, 0x600)


def test_changed_stop_does_not_store_snapshot(counter, monkeypatch):
    memory = counter.memory

    def race(*args, **kwargs):
        result = memory(*args, **kwargs)
        counter.probe.resume()
        counter.probe.pause()
        return result

    monkeypatch.setattr(counter, "memory", race)
    with pytest.raises(ValueError, match="Stopped CPU context changed"):
        capture(counter, 0x600)
    assert not counter.project.debug_artifacts(run=counter.run_id)["artifacts"]


def test_restore_invalidates_search_and_plan(counter):
    project = counter.project
    search = project.memory_search_start(capture(counter, 0x600))["artifact"]
    plan = project.memory_edit_plan(search, offset=0, value=5)["artifact"]
    counter.load_state(counter.save_state()["artifact"])
    with pytest.raises(ValueError, match="context changed"):
        project.memory_search_refine(search, capture(counter, 0x600), mode="unchanged")
    with pytest.raises(ValueError, match="context changed"):
        counter.memory_apply(plan)


def test_state_race_before_dispatch_refuses_write(counter, monkeypatch):
    from fdisbull.runtime_observations import RuntimeMemoryWriteError

    project = counter.project
    search = project.memory_search_start(capture(counter, 0x600))["artifact"]
    plan = project.memory_edit_plan(search, offset=0, value=5)["artifact"]
    write = counter._search_write

    def race(*args):
        counter.probe.resume()
        counter.probe.pause()
        write(*args)

    monkeypatch.setattr(counter, "_search_write", race)
    monkeypatch.setattr(counter.probe, "write_memory", lambda *a, **kw: pytest.fail("unexpected write"))
    with pytest.raises(RuntimeMemoryWriteError, match="Paused state changed since memory capture"):
        counter.memory_apply(plan)
    assert counter.closed
