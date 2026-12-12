"""Rust-DOS project history must survive both guest and database restarts."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from fdisbull.project import Project


@pytest.fixture(name="fixture_server")
def session_server_fixture(monkeypatch):
    server = Path(__file__).parent / "fixtures" / "rust_dos_session_server.py"
    popen = subprocess.Popen

    def launch(arguments, **options):
        return popen([sys.executable, str(server)], **options)

    monkeypatch.setattr(subprocess, "Popen", launch)
    return sys.executable


def target(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "My long name.COM"
    binary.write_bytes(b"\x90\xeb\xfd")
    return binary


def history_roundtrip(tmp_path, executable, *, native=False):
    binary = target(tmp_path)
    database = tmp_path / "test.fdb"
    with Project.create(database, binary, image="com") as project:
        with project.debugger(executable, binary.parent, backend="rust-dos") as session:
            run = session.run_id
            frame = session.screenshot("entry.png")
            assert frame["kind"] == "screenshot"
            assert "png_base64" not in frame
            assert frame["width"] == frame["metadata"]["width"] > 0
            if native:
                session.step()
                saved_ip = session.registers()["ip"]
                assert saved_ip == "0101"
            state = session.save_state()
        assert session.close()["already_closed"]
        assert not project._live_debuggers
        assert list(binary.parent.iterdir()) == [binary]
    with Project(database) as project:
        [record] = project.debug_runs()["runs"]
        assert record["state"] == "closed" and record["ended"]
        assert record["id"] == run
        events = project.db.execute(
            "SELECT operation,evidence FROM debug_events WHERE run=? AND operation IN ('launch','artifact','close') ORDER BY sequence", (run,)
        ).fetchall()
        assert [row["operation"] for row in events] == ["launch", "artifact", "artifact", "close"]
        assert json.loads(events[-1]["evidence"])["process_reaped"]
        artifacts = project.debug_artifacts(run=run)["artifacts"]
        assert [item["id"] for item in artifacts] == [frame["artifact"], state["artifact"]]
        output = tmp_path / "entry.png"
        project.debug_export(frame["artifact"], output)
        data = output.read_bytes()
        assert data.startswith(b"\x89PNG\r\n\x1a\n")
        assert hashlib.sha256(data).hexdigest() == frame["sha256"]
        with project.debugger(executable, binary.parent, backend="rust-dos") as replay:
            assert replay.run_id != run
            if native:
                assert replay.registers()["ip"] == "0100"
            result = replay.load_state(state["artifact"])
            if native:
                assert replay.registers()["ip"] == saved_ip
            assert result["artifact"] == state["artifact"]
            assert result["disk_restore"] is False
            assert replay.status()["live"]
        [loaded] = project.db.execute(
            "SELECT evidence FROM debug_events WHERE run=? AND operation='load-state'",
            (replay.run_id,),
        )
        assert json.loads(loaded["evidence"])["artifact"] == state["artifact"]


def test_history_roundtrip(tmp_path, fixture_server):
    history_roundtrip(tmp_path, fixture_server)


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
def test_native_history_roundtrip(tmp_path):
    history_roundtrip(tmp_path, os.environ["RUST_DOS_BIN"], native=True)


def test_reject_foreign_or_corrupt_checkpoint_before_rpc(tmp_path, fixture_server, monkeypatch):
    binary = target(tmp_path)
    with Project.create(tmp_path / "test.fdb", binary, image="com") as project:
        with project.debugger(fixture_server, binary.parent, backend="rust-dos") as session:
            state = session.save_state()
            monkeypatch.setattr(session.probe, "load_state", lambda *a, **kw: pytest.fail("unexpected load"))
            legacy = dict(state["metadata"])
            del legacy["check_files"], legacy["mounted_files"]
            project.db.execute("UPDATE debug_artifacts SET metadata=?", (json.dumps(legacy),))
            with pytest.raises(ValueError, match="no mounted file evidence"):
                session.load_state(state["artifact"])
            for field in ("format", "backend", "source_sha256", "version_sha256",
                          "emulator_sha256", "runtime_profile", "target", "game_dir"):
                metadata = {**state["metadata"], field: "other"}
                project.db.execute("UPDATE debug_artifacts SET metadata=?", (json.dumps(metadata),))
                with pytest.raises(ValueError, match="checkpoint"):
                    session.load_state(state["artifact"])
            project.db.execute("UPDATE debug_artifacts SET metadata=?, sha256=?",
                               (json.dumps(state["metadata"]), "0" * 64))
            with pytest.raises(ValueError, match="hash mismatch"):
                session.load_state(state["artifact"])
            project.db.rollback()


def test_spawn_error_reaps_process_and_removes_alias(tmp_path, fixture_server):
    binary = target(tmp_path)
    spawned = []

    def reject(process):
        spawned.append(process)
        raise RuntimeError("spawn rejected")

    with Project.create(tmp_path / "test.fdb", binary, image="com") as project:
        with pytest.raises(RuntimeError, match="spawn rejected"):
            project.debugger(fixture_server, binary.parent, backend="rust-dos", _on_spawn=reject)
        assert spawned[0].poll() is not None
        assert not project._live_debuggers
        assert not project.debug_runs()["runs"]
        assert list(binary.parent.iterdir()) == [binary]


def test_cleanup_failure_preserves_original_error(tmp_path, fixture_server, monkeypatch):
    binary = target(tmp_path)
    with Project.create(tmp_path / "test.fdb", binary, image="com") as project:
        with pytest.raises(ValueError, match="body failed") as caught:
            with project.debugger(fixture_server, binary.parent, backend="rust-dos") as session:
                close_probe = session.probe.close

                def fail_after_quit():
                    close_probe()
                    raise RuntimeError("close failed")

                monkeypatch.setattr(session.probe, "close", fail_after_quit)
                raise ValueError("body failed")
        assert "close failed" in caught.value.__notes__[0]
        assert not project._live_debuggers
        assert list(binary.parent.iterdir()) == [binary]
        [record] = project.debug_runs()["runs"]
        assert record["ended"] and record["state"] == "failed"


def test_wrong_entry_bytes_refuse_launch_and_clean_alias(tmp_path, fixture_server, monkeypatch):
    from fdisbull.rust_dos_probe import RustDOSProbe

    binary = target(tmp_path)
    with Project.create(tmp_path / "entry.fdb", binary, image="com") as project:
        monkeypatch.setattr(RustDOSProbe, "memory", lambda *args, **kwargs: {"base64": "AAAA"})
        with pytest.raises(ValueError, match="entry bytes"):
            project.debugger(fixture_server, binary.parent, backend="rust-dos")
        assert list(binary.parent.iterdir()) == [binary]
        assert not project._live_debuggers
        assert not project.debug_runs()["runs"]
