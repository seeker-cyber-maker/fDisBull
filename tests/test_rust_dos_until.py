"""Owned pre-execution stops without executing the matched instruction."""

import json
import os

import pytest

from fdisbull.project import Project
from test_rust_dos_mapping import _project
from test_rust_dos_backend import local_session_fixture as local_session_fixture


native = pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
JUMP = dict(kind="mnemonic", equals="jmp")


@native
@pytest.mark.parametrize("mz", [False, True])
def test_exact_and_initial_stop(tmp_path, mz):
    with _project(tmp_path, mz) as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], tmp_path, backend="rust-dos") as session:
            first = session.trace_until(JUMP, max_steps=0)
            assert first["outcome"] == "step_budget", first
            assert not first["matched"] and first["attempted_steps"] == 0
            hit = session.trace_until(JUMP, max_steps=1)
            assert hit["exact_stop"] and hit["steps"] == 1, hit
            expected = 0x10013 if mz else 0x10101
            assert hit["matched_event"]["site"]["address"] == expected
            assert hit["matched_event"]["observation"]["instruction_completed"] is False
            count = session.status()["icount"]
            again = session.trace_until(dict(kind="pc-range", space="project", start=expected, end=expected + 1),
                                        max_steps=0)
            assert again["matched"] and again["steps"] == 0
            assert session.status()["icount"] == count
            assert session.registers()["project_address"] == hex(expected)
            assert session.status()["trace"]["active"] is False
    with Project(tmp_path / "test.fdb") as reopened:
        row = reopened.db.execute("SELECT * FROM debug_artifacts WHERE id=?", (hit["trace_artifact"],)).fetchone()
        assert row["kind"] == "trace-until"
        assert len(json.loads(bytes(row["data"]))["events"]) == 2


@native
def test_conditional_loop_and_edited_code(tmp_path):
    path = tmp_path / "BRANCH.COM"
    path.write_bytes(bytes.fromhex("b90200 49 75fd ebfe"))
    with Project.create(tmp_path / "branch.fdb", path, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], tmp_path, backend="rust-dos",
                              deterministic=True) as session:
            result = session.trace_until(dict(kind="nonsequential"), max_steps=4)
            assert result["exact_stop"] and result["steps"] == 3, result
            assert session.registers()["ip"] == "0103" and session.registers()["cx"] == "0001"
            session.write_memory(session.registers()["project_address"], "90", expected_hex="49")
            miss = session.trace_until(dict(kind="mnemonic", equals="nop"))
            assert not miss["exact_stop"] and miss["outcome"] == "unqualified_interval"
            assert session.registers()["ip"] == "0103"


@native
def test_different_fetch_refuses_match(tmp_path, monkeypatch):
    with _project(tmp_path, False) as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], tmp_path, backend="rust-dos") as session:
            query = session.probe.trace_query

            def interrupted(**options):
                page = query(**options)
                page["entries"][0]["cs"] = "F000"
                return page

            monkeypatch.setattr(session.probe, "trace_query", interrupted)
            result = session.trace_until(JUMP, max_steps=1)
            assert result["outcome"] == "unqualified_interval"
            assert not result["matched"] and result["steps"] == 0
            assert session.status()["paused"] is True


@native
def test_exit_or_outside_instruction_never_matches(tmp_path):
    path = tmp_path / "EXIT.COM"
    path.write_bytes(bytes.fromhex("b82a4c cd21"))
    with Project.create(tmp_path / "exit.fdb", path, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], tmp_path, backend="rust-dos") as session:
            result = session.trace_until(JUMP, max_steps=10)
            assert result["outcome"] in ("exited", "unqualified_interval"), result
            assert not result["matched"] and session.status()["paused"]


def test_validation(local_session):
    with pytest.raises(ValueError, match="max_steps"):
        local_session.trace_until(JUMP, max_steps=10000)
    with pytest.raises(ValueError, match="queue"):
        local_session.trace_until(JUMP, action=dict(op="keyboard.press", key="a"))


@native
def test_outer_timeout_and_existing_controls(tmp_path, monkeypatch):
    with _project(tmp_path, False) as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], tmp_path, backend="rust-dos") as session:
            count = session.status()["icount"]
            with session.probe.request_budget(0.0):
                result = session.trace_until(JUMP)
                assert result["outcome"] == "timeout" and not result["attempted_steps"]
                assert session.probe._request_deadline == 0.0
            session.probe.trace_start(count=2)
            try:
                assert session.trace_until(JUMP)["outcome"] == "foreign_stop"
                assert session.status()["trace"]["remaining"] == 2
            finally:
                session.probe.trace_stop()
            assert session.status()["icount"] == count
            request = session.probe._json_request

            def lose_reply(method, path, *args, **kwargs):
                reply = request(method, path, *args, **kwargs)
                if path == "/api/control/step":
                    raise TimeoutError("lost single-step acknowledgment")
                return reply

            monkeypatch.setattr(session.probe, "_json_request", lose_reply)
            result = session.trace_until(JUMP)
            assert result["outcome"] == "timeout" and not result["matched"]
            assert session.status()["paused"] and not session.status()["trace"]["active"]
