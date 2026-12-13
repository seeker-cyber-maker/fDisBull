"""Foreground JSON-lines client for a deterministic DOS drawing session."""
import json
import os
from pathlib import Path
import select
import signal
from struct import pack
import subprocess
import sys

import pytest

from fdisbull.cli import parser
from fdisbull.project import Project
from test_rust_dos_pointer import PAD


def test_debug_deterministic_option(capsys):
    cli = parser()
    with pytest.raises(SystemExit) as done:
        cli.parse_args(["debug", "--help"])
    assert done.value.code == 0
    help_text = capsys.readouterr().out
    assert "--deterministic" in help_text and "rust-dos" in help_text
    args = cli.parse_args(["debug", "pad.fdb", "--backend", "rust-dos",
                           "--game-dir", "game", "--executable", "rust-dos", "--deterministic"])
    assert args.backend == "rust-dos" and args.deterministic is True


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX process groups and pipe polling")
@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
@pytest.mark.parametrize("real_mode", [False, True])
def test_native_workspace_pointer_restore(tmp_path, real_mode):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "PAD.COM"
    binary.write_bytes(PAD)
    database = tmp_path / "pad.fdb"
    with Project.create(database, binary, image="com", load_segment=0x1000) as project:
        project.analyze()

    command = [sys.executable, "-m", "fdisbull", "debug", str(database),
               "--backend", "rust-dos", "--game-dir", str(game), "--deterministic",
               "--executable", os.environ["RUST_DOS_BIN"], "--boot-timeout-ms", "45000"]
    if real_mode:
        command.append("--real-mode")
    env = os.environ.copy()
    source = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [source, env.get("PYTHONPATH")]))
    with subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, start_new_session=True) as process:
        def receive(identifier, ok):
            assert select.select([process.stdout], [], [], 60)[0], identifier
            line = process.stdout.readline()
            assert line, identifier
            reply = json.loads(line)
            assert reply["id"] == identifier and reply["ok"] is ok, reply
            return reply["result" if ok else "error"]

        def request(method, *, ok=True, **params):
            message = {"id": method, "method": method, "params": {"run": run, **params}}
            print(json.dumps(message), file=process.stdin, flush=True)
            return receive(method, ok)

        def advance():
            step = request("debug-run", guest_ms=250, timeout_ms=5000)
            assert step["outcome"] == "guest_time" and step["deterministic"]
            assert step["status"]["stop"]["op"] == step["op"]

        def frame():
            return request("debug-frame-probe", points=[[74, 40], [75, 41], [76, 42]])

        def record():
            return request("debug-memory", address="1000:0102", length=8)["hex"]

        def draw(before):
            click = request("debug-click", x=74, y=40, frame_id=before["frame_id"],
                            mode_id=before["mode_id"])
            assert click["held"] and click["queued"] > 0 and not click["delivered"]
            pending = request("debug-input-result", operation=click["op"])
            assert pending["state"] == "pending" and not pending["delivered"]
            assert record() == "000000000000ffff"
            advance()
            delivered = request("debug-input-result", operation=click["op"])
            assert delivered["delivered"] and delivered["state"] == "done"
            assert record() == pack("<HHHH", 1, 74, 20, 0).hex()
            after = frame()
            first, second, outside = [s["rgb"] for s in after["samples"]]
            assert first == second and outside == [0, 0, 0]
            assert first[0] > 100 and max(first[1:]) < 30
            grid = request("debug-frame-probe", points=[[37, 20]], cell_grid=[320, 200])
            assert grid["frame_sha256"] == after["frame_sha256"]
            assert grid["frame_id"] == after["frame_id"]
            assert grid["samples"] == [dict(x=75, y=41, cell=[37, 20], rgb=second,
                                            rgb6=[v >> 2 for v in second])]
            return click["op"], after["frame_sha256"]

        try:
            launch = receive("launch", True)
            run = launch["run"]
            assert launch["capabilities"]["deterministic"]
            assert launch["capabilities"]["frame_probe_cell_grid"] is True
            assert launch["capabilities"]["real_mode_requested"] is real_mode
            advance()
            saved = request("debug-save-anchor-stone")
            before = frame()
            assert all(sample["rgb"] == [0, 0, 0] for sample in before["samples"])
            operation, painted = draw(before)
            loaded = request("debug-load-anchor-stone", artifact=saved["artifact"])
            assert loaded["input_leases_cleared"] and loaded["program_exit_armed"]
            restored = frame()
            assert restored["frame_sha256"] == before["frame_sha256"] != painted
            assert restored["frame_id"] != before["frame_id"]
            assert request("debug-input-result", operation=operation, ok=False)["type"] == "ValueError"
            stale = request("debug-click", x=74, y=40, frame_id=before["frame_id"], ok=False)
            assert stale["type"] == "ValueError" and "frame_id" in stale["message"]
            assert draw(restored)[1] == painted
            assert request("debug-stop") == {"run": run, "closed": True, "process_reaped": True}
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
        [entry] = project.debug_runs()["runs"]
        assert entry["id"] == run and entry["state"] == "closed" and entry["ended"]
        with pytest.raises(ProcessLookupError):
            os.kill(entry["metadata"]["pid"], 0)
