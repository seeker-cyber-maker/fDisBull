"""Native regression for the foreground Rust-DOS JSON-lines command."""

import hashlib
import json
import os
import select
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from fdisbull.project import Project


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX pipe polling and process groups")
@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
@pytest.mark.parametrize("deterministic", [False, True])
def test_native_debug_cli(tmp_path, deterministic):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "LOOP.COM"
    binary.write_bytes(b"\xeb\xfe")
    database = tmp_path / "loop.fdb"
    with Project.create(database, binary, image="com", load_segment=0x1000) as project:
        project.analyze()
        saved = project.debug_save_script("entry.json", {
            "format": "fdisbull-script-1", "backend": "rust-dos",
            "steps": [
                {"op": "registers", "as": "entry"},
                {"op": "assert", "value": "$entry.project_address", "equals": "0x10100"},
                {"op": "screen-text"},
            ],
        })

    command = [
        sys.executable, "-m", "fdisbull", "debug", str(database),
        "--backend", "rust-dos", "--game-dir", str(game),
        "--executable", os.environ["RUST_DOS_BIN"], "--boot-timeout-ms", "45000",
    ]
    if deterministic:
        command.append("--deterministic")
    env = os.environ.copy()
    source = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (source, env.get("PYTHONPATH"))))
    with subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, start_new_session=True) as process:
        def receive(identifier, *, ok=True):
            assert select.select([process.stdout], [], [], 60)[0], identifier
            line = process.stdout.readline()
            assert line, identifier
            reply = json.loads(line)
            assert reply["id"] == identifier and reply["ok"] is ok, reply
            return reply["result" if ok else "error"]

        def request(method, *, ok=True, **params):
            message = {"id": method, "method": method, "params": {"run": run, **params}}
            print(json.dumps(message), file=process.stdin, flush=True)
            return receive(method, ok=ok)

        try:
            launch = receive("launch")
            assert launch["backend"] == "rust-dos" and launch["state"] == "paused"
            run = launch["run"]
            assert launch["capabilities"]["deterministic"] is deterministic
            error = request("debug-status", run="not-a-live-run", ok=False)
            assert error["type"] == "ValueError"
            assert request("debug-registers")["project_address"] == "0x10100"
            report = request("debug-script", script_id=saved["script_id"])
            assert report["ok"] and report["completed_steps"] == 3
            assert report["script_sha256"] == saved["sha256"]
            previous_stop = launch["stop_seq"]
            stops = []
            for address in ("0x10100", "1000:0100"):
                bp = request("debug-breakpoint", address=address)
                assert bp["bytes_verified"] and bp["runtime_bytes"] == "ebfe"
                assert bp["project_address"] == "0x10100"
                hit = request("debug-run", timeout_ms=2500)
                stop = hit["status"]["stop"]
                assert stop["reason"] == "breakpoint"
                assert stop["breakpoint"] == bp["breakpoint_id"]
                assert stop["cs_ip"] == bp["address"]
                assert hit["status"]["stop_seq"] > previous_stop
                previous_stop = hit["status"]["stop_seq"]
                stops.append(previous_stop)
                assert hit["outcome"] == "breakpoint" and hit["state"] == "paused"
                assert request("debug-registers")["project_address"] == "0x10100"
                deleted = request("debug-delete-breakpoint", breakpoint_id=bp["breakpoint_id"])
                assert deleted["deleted"] == bp["breakpoint_id"]
                assert request("debug-status")["breakpoints"] == 0
            samples = request("debug-frame-probe", points=[[0, 0], [1, 1]])
            assert len(samples["samples"]) == 2
            if deterministic:
                held = request("debug-mouse-down", x=10, y=20, frame_id=samples["frame_id"])
                assert held["held"] and not held["delivered"]
                assert request("debug-input-result", operation=held["op"])["state"] == "pending"
                assert request("debug-mouse-move", x=30, y=40)["held"]
                released = request("debug-mouse-up", lease=held["lease"])
                assert released["held"] and released["consumed"]
                advance = request("debug-run", guest_ms=250, timeout_ms=3000)
                assert advance["outcome"] == "guest_time" and advance["deterministic"]
                assert request("debug-input-result", operation=released["op"])["delivered"]
            screen = request("debug-screen-text")["text"]
            assert isinstance(screen, str) and screen.strip()
            frame = request("debug-screenshot")
            assert frame["kind"] == "screenshot"
            stopped = request("debug-stop")
            assert stopped == {"run": run, "closed": True, "process_reaped": True}
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
                raise
        assert process.returncode == 0

    with Project(database) as project:
        [record] = project.debug_runs()["runs"]
        assert record["id"] == run and record["ended"] and record["state"] == "closed"
        with pytest.raises(ProcessLookupError):
            os.kill(record["metadata"]["pid"], 0)
        events = project.db.execute(
            "SELECT operation,evidence FROM debug_events WHERE run=? ORDER BY sequence", (run,)
        ).fetchall()
        operations = [row["operation"] for row in events]
        assert operations[0] == "launch" and operations[-1] == "close"
        assert operations.count("breakpoint") == 2
        runs = [json.loads(row["evidence"]) for row in events if row["operation"] == "run"]
        if deterministic:
            assert runs.pop()["outcome"] == "guest_time"
        assert [event["status"]["stop_seq"] for event in runs] == stops
        assert all(event["outcome"] == "breakpoint" for event in runs)
        artifacts = project.debug_artifacts(run=run)["artifacts"]
        assert {row["id"] for row in artifacts} == {
            report["script_artifact"], report["artifact"], frame["artifact"]
        }
        [artifact] = [row for row in artifacts if row["kind"] == "screenshot"]
        assert artifact["id"] == frame["artifact"]
        output = tmp_path / "frame.png"
        project.debug_export(artifact["id"], output)
        assert hashlib.sha256(output.read_bytes()).hexdigest() == frame["sha256"]
