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
@pytest.mark.parametrize("watch", [True, False])
def test_admit_previous_stop_only_after_removing_native_control(tmp_path, watch):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "POINT.COM"
    binary.write_bytes(bytes.fromhex("b80700 a30801 ebfe 0000"))
    with Project.create(tmp_path / "point.fdb", binary, image="com") as project:
        project.analyze()
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos") as session:
            point = session.watchpoint("1000:0108", length=2) if watch else session.breakpoint("1000:0106")
            assert session.run(timeout_ms=5000)["outcome"] == ("watchpoint" if watch else "breakpoint")
            before = session.status()
            blocked = session.trace_until(JUMP, max_steps=1)
            assert blocked["outcome"] == "foreign_stop" and blocked["attempted_steps"] == 0
            if watch:
                session.delete_watchpoint(point["watchpoint_id"])
            else:
                session.delete_breakpoint(point["breakpoint_id"])
            result = session.trace_until(JUMP, max_steps=0)
            assert result["exact_stop"] and result["matched"] and not result["attempted_steps"]
            assert result["current_stop"]["stop_reason"] == ("watchpoint" if watch else "breakpoint")
            assert session.status()["icount"] == before["icount"]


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
    with pytest.raises(ValueError, match="custom key gaps"):
        local_session.trace_until(JUMP, action=dict(op="keyboard.press", key="a", gap_ms=20))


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


@native
@pytest.mark.parametrize("deterministic", [False, True])
def test_action_dispatched_once_then_bios_consumes_key(tmp_path, deterministic, monkeypatch):
    # Two NOPs, wait for a BIOS key, store AX in DX, stay in the loop.
    binary = tmp_path / "KEY.COM"
    binary.write_bytes(bytes.fromhex("90 90 b400 cd16 89c2 ebfe"))
    with Project.create(tmp_path / "test.fdb", binary, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], tmp_path, backend="rust-dos",
                              deterministic=deterministic) as session:
            send = session.probe.key
            calls = []

            def count(*args, **kwargs):
                calls.append(args)
                return send(*args, **kwargs)

            monkeypatch.setattr(session.probe, "key", count)
            key = dict(op="keyboard.press", key="a")
            skip = session.trace_until(dict(kind="mnemonic", equals="nop"), action=key)
            assert skip["exact_stop"] and skip["action"]["dispatch"] == "skipped_initial_match"
            zero = session.trace_until(JUMP, action=key, max_steps=0)
            assert zero["action"]["dispatch"] == "not_dispatched" and not calls
            hit = session.trace_until(dict(kind="mnemonic", equals="mov"), action=key, max_steps=2)
            if deterministic or hit["matched"]:
                assert hit["exact_stop"] and hit["steps"] == 2, hit["error"]
                assert session.registers()["ip"] == "0102"
            else:
                # Ordinary input can interrupt the very next fetch.
                assert hit["outcome"] == "unqualified_interval" and not hit["exact_stop"]
                assert hit["error"]["type"] == "UnqualifiedBoundary"
            action = hit["action"]
            assert action["dispatch"] == "queued" and not action["game_consumption_proven"]
            assert calls == [("a",)]
            if deterministic:
                assert action["receipt"]["held"] and not action["receipt"]["delivered"]
            result = session.run(guest_ms=100)
            assert result["outcome"] == "guest_time"
            assert session.registers()["dx"] == "1E61"
            assert calls == [("a",)] and not action["game_consumption_proven"]
            row = project.db.execute("SELECT data FROM debug_artifacts WHERE id=?",
                                     (hit["trace_artifact"],)).fetchone()
            assert json.loads(row["data"])["action"] == action


@native
def test_click_receipt_and_initial_match(tmp_path, monkeypatch):
    with _project(tmp_path, False) as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], tmp_path, backend="rust-dos",
                              deterministic=True) as session:
            calls = []
            mouse = session.probe.mouse

            def send(*args, **kwargs):
                calls.append((args, kwargs["action"]))
                return mouse(*args, **kwargs)

            monkeypatch.setattr(session.probe, "mouse", send)
            click = dict(op="click", x=10, y=20)
            hit = session.trace_until(JUMP, max_steps=1, action=click)
            assert hit["exact_stop"] and hit["action"]["dispatch"] == "queued", hit["error"]
            assert not hit["action"]["game_consumption_proven"]
            again = session.trace_until(JUMP, max_steps=1, action=click)
            assert again["action"]["dispatch"] == "skipped_initial_match"
            assert calls == [((10, 20), "click")]


@native
@pytest.mark.parametrize("fault", ["lost_input", "changed_pc", "lost_step", "stale_initial", "cancelled"])
def test_dispatch_failure_preserves_partial_evidence(tmp_path, monkeypatch, fault):
    with _project(tmp_path, False) as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], tmp_path, backend="rust-dos",
                              deterministic=True) as session:
            request = session.probe._json_request
            sent = []

            def intercept(method, path, *args, **kwargs):
                response = request(method, path, *args, **kwargs)
                if path == "/api/input/key":
                    sent.append(response["op"])
                    if fault == "cancelled":
                        raise KeyboardInterrupt
                    if fault == "lost_input":
                        raise TimeoutError("injected lost input response")
                    if fault == "changed_pc":
                        session.step()
                elif path == "/api/control/step" and fault == "lost_step":
                    raise TimeoutError("injected lost step response")
                return response

            monkeypatch.setattr(session.probe, "_json_request", intercept)
            action = dict(op="keyboard.press", key="a")
            if fault == "stale_initial":
                with session.probe.request_budget(0.0):
                    result = session.trace_until(JUMP, action=action)
                assert not sent and result["action"]["dispatch"] == "not_dispatched"
            else:
                if fault == "cancelled":
                    with pytest.raises(KeyboardInterrupt) as caught:
                        session.trace_until(JUMP, action=action)
                    result = caught.value.result
                else:
                    result = session.trace_until(JUMP, action=action)
                assert len(sent) == 1
                if fault in ("lost_input", "cancelled"):
                    assert result["action"]["dispatch"] == "uncertain"
                else:
                    assert result["action"]["dispatch"] == "queued"
                    assert result["action"]["receipt"]["op"] == sent[0]
                assert result["attempted_steps"] == int(fault == "lost_step")
            assert result["outcome"] == {"changed_pc": "unqualified_interval", "cancelled": "cancelled"}.get(fault, "timeout")
            assert not result["exact_stop"] and not result["action"]["game_consumption_proven"]
            row = project.db.execute("SELECT data FROM debug_artifacts WHERE id=?",
                                     (result["trace_artifact"],)).fetchone()
            document = json.loads(row["data"])
            assert document["action"] == result["action"] and not document["window"]["closed"]
            assert session.status()["paused"] and not session.status()["trace"]["active"]
