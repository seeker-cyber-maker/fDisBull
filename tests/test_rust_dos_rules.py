"""Finite guarded edits over an authored DOS scalar and timed DOS execution."""

import os
import time

import pytest

from fdisbull.project import Project
from test_rust_dos_history import session_server_fixture as session_server_fixture
from test_rust_dos_search import PROGRAM, capture


native = pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")


def make_rule(session, compare=8, **options):
    start = int(session.registers()["cs"], 16) * 16 + 0x106
    project = session.project
    search = project.memory_search_start(capture(session, start), mode="equal", value=7)
    rule = project.memory_rule_create(search["artifact"], offset=1, value=99,
                                      condition="equal", compare_value=compare, **options)
    return rule["artifact"]


@native
def test_native_conditional_budget_and_reopen(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    path = game / "INC.COM"
    path.write_bytes(PROGRAM)
    database = tmp_path / "rules.fdb"
    with Project.create(database, path, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos",
                              deterministic=True) as session:
            rule = make_rule(session, max_applications=1)
            report = session.script(script={"format": "fdisbull-script-1", "backend": "rust-dos",
                                            "steps": [{"op": "memory-rule-run", "rule": rule,
                                                       "ticks": 4, "interval_ms": 2}]})
            assert report["ok"], report["error"]
            result = report["steps"][0]["result"]
            assert result["outcome"] == "rule_exhausted", result
            assert not result["complete"] and result["completed_ticks"] == 2
            assert [r["applied"] for r in result["recent_ticks"]] == [False, True]
            assert result["progress"]["reason"] == "application_budget"
            assert result["progress"]["last"]["write_receipt"]["verified"]
            assert session.memory("DS:0106", length=3)["hex"] == "076307"
            assert not session.memory_rule_tick(rule)["tick_executed"]
    with Project(database) as project:
        progress = project.memory_rule_info(rule)["progress"]
        assert (progress["ticks"], progress["attempts"], progress["applications"]) == (2, 1, 1)
    assert path.read_bytes() == PROGRAM


@native
def test_native_restore_invalidates_manual_rule(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    path = game / "INC.COM"
    path.write_bytes(PROGRAM)
    with Project.create(tmp_path / "rules.fdb", path, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos") as session:
            rule = make_rule(session)
            assert session.memory_rule_tick(rule)["reason"] == "condition_not_satisfied"
            session.step()
            session.load_state(session.save_state()["artifact"])
            disabled = session.memory_rule_tick(rule)
            assert disabled["status"] == "disabled" and "epoch" in disabled["error"]
            assert disabled["attempts"] == 0 and not disabled["applied"]
            assert session.memory("DS:0107", length=1)["hex"] == "08"


@native
def test_recording_hook_ends_the_guest_interval_before_a_second_tick(tmp_path):
    from test_rust_dos_layers import machine, start

    with machine(tmp_path, PROGRAM.hex()) as project, start(project, tmp_path) as session:
        rule = make_rule(session, max_applications=1)
        session.hook("1000:0104", actions=[dict(op="layers", layers=[])])
        result = session.memory_rule_run(rule, ticks=2, interval_ms=2)
        assert result["outcome"] == "hook"
        assert result["completed_ticks"] == 1 and result["progress"]["attempts"] == 0
        assert session.memory("DS:0106", length=3)["hex"] == "070807"
        assert session.memory_rule_tick(rule)["applied"]
        assert session.memory("DS:0106", length=3)["hex"] == "076307"


def test_rule_refuses_a_later_stop_with_the_same_selected_bytes(tmp_path, fixture_server, monkeypatch):
    game = tmp_path / "game"
    game.mkdir()
    path = game / "INC.COM"
    path.write_bytes(PROGRAM)
    with Project.create(tmp_path / "rules.fdb", path, image="com") as project:
        with project.debugger(fixture_server, game, backend="rust-dos") as session:
            start = int(session.registers()["cs"], 16) * 16 + 0x106
            search = project.memory_search_start(capture(session, start))
            rule = project.memory_rule_create(search["artifact"], offset=1, value=99)["artifact"]
            original = session.memory_apply
            before = session.memory("lin:" + hex(start), length=3)["hex"]

            def moved(plan):
                session.probe.resume()
                session.probe.pause()
                return original(plan)

            monkeypatch.setattr(session, "memory_apply", moved)
            result = session.memory_rule_tick(rule)
            assert result["status"] == "disabled" and not result["applied"]
            assert "stopped observation" in result["error"]
            assert not session.closed and session.memory("lin:" + hex(start), length=3)["hex"] == before


@native
def test_native_exit_preempts_next_tick(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    path = game / "EXIT.COM"
    path.write_bytes(bytes.fromhex("b82a4c cd21 90 070707"))
    with Project.create(tmp_path / "rules.fdb", path, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos",
                              deterministic=True) as session:
            rule = make_rule(session)
            result = session.memory_rule_run(rule, ticks=2, interval_ms=100)
            assert result["outcome"] == "guest_exit"
            assert result["completed_ticks"] == 1 and result["progress"]["status"] == "disabled"
            assert result["progress"]["attempts"] == 0


def test_periodic_requires_deterministic_and_honors_outer_deadline(tmp_path, fixture_server):
    game = tmp_path / "game"
    game.mkdir()
    path = game / "INC.COM"
    path.write_bytes(PROGRAM)
    with Project.create(tmp_path / "rules.fdb", path, image="com") as project:
        with project.debugger(fixture_server, game, backend="rust-dos") as session:
            start = int(session.registers()["cs"], 16) * 16 + 0x106
            search = project.memory_search_start(capture(session, start))
            rule = project.memory_rule_create(search["artifact"], offset=1, value=99)["artifact"]
            with pytest.raises(ValueError, match="deterministic"):
                session.memory_rule_run(rule, ticks=2)
            from fdisbull.debug_script import validate_script
            script = {"format": "fdisbull-script-1", "backend": "rust-dos",
                      "steps": [{"op": "memory-rule-tick", "rule": rule},
                                {"op": "memory-rule-run", "rule": rule, "ticks": 2}]}
            validate_script(script)
            with pytest.raises(ValueError, match="deterministic"):
                validate_script(script, session=session)
            session.deterministic = True
            deadline = time.monotonic() - 1
            with session.probe.request_budget(deadline):
                result = session.memory_rule_run(rule, ticks=2)
                assert result["outcome"] == "host_timeout" and result["completed_ticks"] == 0
                assert session.probe._request_deadline == deadline
            assert project.memory_rule_info(rule)["progress"]["ticks"] == 0


def test_rule_refuses_resume_between_region_and_scalar(tmp_path, fixture_server, monkeypatch):
    game = tmp_path / "game"
    game.mkdir()
    path = game / "INC.COM"
    path.write_bytes(PROGRAM)
    with Project.create(tmp_path / "rules.fdb", path, image="com") as project:
        with project.debugger(fixture_server, game, backend="rust-dos") as session:
            start = int(session.registers()["cs"], 16) * 16 + 0x106
            search = project.memory_search_start(capture(session, start))
            rule = project.memory_rule_create(search["artifact"], offset=1, value=99)["artifact"]
            paused = session._search_paused
            stops = []

            def changed_stop():
                if len(stops) == 2:
                    session.probe.resume()
                    session.probe.pause()
                stops.append(paused())
                return stops[-1]

            monkeypatch.setattr(session, "_search_paused", changed_stop)
            result = session.memory_rule_tick(rule)
            assert result["status"] == "disabled" and result["attempts"] == 0
            assert "paused state changed" in result["error"]


def test_rule_rounds_fractional_start_up_and_rejects_short_elapsed_time(monkeypatch):
    from fdisbull.rust_dos_backend import RustDOSSession

    session = object.__new__(RustDOSSession)
    start = 500_000
    monkeypatch.setattr(session, "_raw_status", lambda: dict(
        paused=True, deterministic=True, activity=dict(emulated_ns=start)))

    def short_run(*, guest_ms, timeout_ms, stop_on_hook):
        assert guest_ms == 3 and timeout_ms == 1000 and stop_on_hook is True
        return dict(outcome="guest_time", guest_start_ns=start, deterministic=True,
                    status=dict(paused=True, activity=dict(emulated_ns=2_000_000)))

    monkeypatch.setattr(session, "run", short_run)
    with pytest.raises(ValueError, match="elapsed time"):
        session._rule_guest_slice(2, 1000)
