"""The JSON server must only expose launches that returned an initial status."""
import sqlite3
from types import SimpleNamespace

import pytest

from fdisbull.debugger import DebugWorkspace
from fdisbull.dosbox_rpc import DebuggerError
from fdisbull.project import Project


@pytest.mark.parametrize("error_type", [DebuggerError, KeyboardInterrupt])
@pytest.mark.parametrize("close_failed", [False, True])
def test_first_status_failure_releases_only_the_new_project(tmp_path, monkeypatch, error_type, close_failed):
    failure = error_type("stopped state refused")
    path = tmp_path / "launch.fdb"
    program = tmp_path / "BOOT.COM"
    program.write_bytes(bytes.fromhex("b8254ccd21"))
    with Project.create(path, program, image="com"):
        pass

    workspace = DebugWorkspace()
    retained = object()
    workspace.sessions["retained"] = retained
    calls = []
    opened = []

    def launch(project, **params):
        opened.append(project)

        def status():
            calls.append("status")
            raise failure

        def close():
            calls.append("close")
            if close_failed:
                raise OSError("profile cleanup failed")

        session = SimpleNamespace(run_id="new-run", project=project, status=status, close=close)
        project._live_debuggers.append(session)
        return session

    monkeypatch.setattr(Project, "debugger", launch)
    with pytest.raises(type(failure)) as caught:
        workspace.invoke("debug-launch", path, {"backend":"qemu-dos"})
    assert caught.value is failure
    assert calls == ["status", "close"]
    assert workspace.sessions == {"retained":retained} and not workspace.async_runs
    if close_failed:
        assert any("profile cleanup failed" in note for note in failure.__notes__)
    with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
        opened[0].db.execute("SELECT 1")


def test_successful_first_status_publishes_one_live_run(tmp_path, monkeypatch):
    path = tmp_path / "launch.fdb"
    program = tmp_path / "MAIN.COM"
    program.write_bytes(bytes.fromhex("b8254ccd21"))
    with Project.create(path, program, image="com"):
        pass
    workspace = DebugWorkspace()
    calls = []
    session = SimpleNamespace(run_id="owned")

    def launch(project, **params):
        session.project = project
        project._live_debuggers.append(session)
        return session

    def status():
        calls.append("status")
        assert not workspace.sessions
        return {"run":"owned", "state":"stopped"}

    def close():
        calls.append("close")
        session.project._live_debuggers.remove(session)

    session.status, session.close = status, close
    monkeypatch.setattr(Project, "debugger", launch)
    result = workspace.invoke("debug-launch", path, {"backend":"qemu-dos"})
    assert result == {"run":"owned", "state":"stopped"}
    assert workspace.sessions == {"owned":session}
    workspace.close()
    assert calls == ["status", "close"] and not workspace.sessions


def test_duplicate_first_status_keeps_the_registered_owner(tmp_path, monkeypatch):
    path = tmp_path / "launch.fdb"
    program = tmp_path / "MAIN.COM"
    program.write_bytes(bytes.fromhex("b8254ccd21"))
    with Project.create(path, program, image="com"):
        pass
    workspace = DebugWorkspace()
    existing = object()
    workspace.sessions["duplicate"] = existing
    closed = []

    def launch(project, **params):
        session = SimpleNamespace(run_id="duplicate", project=project,
                                  status=lambda: {"run": "duplicate"},
                                  close=lambda: closed.append(project))
        project._live_debuggers.append(session)
        return session

    monkeypatch.setattr(Project, "debugger", launch)
    with pytest.raises(DebuggerError, match="already registered"):
        workspace.invoke("debug-launch", path, {"backend": "qemu-dos"})
    assert workspace.sessions == {"duplicate": existing} and len(closed) == 1
    with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
        closed[0].db.execute("SELECT 1")
