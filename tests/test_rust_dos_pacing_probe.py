"""Private bounded launch configuration and stock deterministic endpoints."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import pytest

from fdisbull.rust_dos_probe import RustDOSProbe, RustDOSProbeError


@pytest.mark.parametrize("value", [True, False, 0, -1, 600001, 1.0, "1", "1)\n[autoexec]"])
def test_launch_wait_rejects_non_duration(tmp_path, value):
    with pytest.raises(RustDOSProbeError, match="launch_fast_ms"):
        RustDOSProbe(sys.executable, tmp_path, deterministic=True, launch_fast_ms=value)


def test_launch_wait_requires_deterministic(tmp_path):
    with pytest.raises(RustDOSProbeError, match="deterministic"):
        RustDOSProbe(sys.executable, tmp_path, launch_fast_ms=1)


def test_rejects_guest_visible_configuration(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    with pytest.raises(RustDOSProbeError, match="outside game_dir"):
        RustDOSProbe(sys.executable, tmp_path, deterministic=True, launch_fast_ms=1).start()
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("real_mode,duration", [(False, 1), (True, 600000)])
def test_private_profile_and_spawn_failure_cleanup(tmp_path, monkeypatch, real_mode, duration):
    game = tmp_path / "guest"
    game.mkdir()
    roots = []

    def inspect(args, **kwargs):
        assert "--no-config" not in args and "--deterministic" in args
        assert kwargs["cwd"] == str(game.resolve())
        config = Path(args[args.index("--config") + 1])
        roots.append(config.parent)
        assert game.resolve() not in config.resolve().parents
        assert config.read_text() == "[emulator]\n" + ("ems=false\n" if real_mode else "")
        name = args[args.index("--game") + 1]
        profile = config.parent / "games" / f"{name}.conf"
        assert profile.read_text() == f"[game]\nname=fast\ninput=(WAIT:{duration})\n[autoexec]\n:fast\n"
        raise OSError("test spawn failure")

    monkeypatch.setattr(subprocess, "Popen", inspect)
    probe = RustDOSProbe(sys.executable, game, log_path=tmp_path / "worker.log",
                         deterministic=True, real_mode=real_mode, launch_fast_ms=duration)
    with pytest.raises(RustDOSProbeError, match="test spawn failure"):
        probe.start()
    assert not roots[0].exists()
    assert not list(game.iterdir())


def test_frames_validates_query_before_request(tmp_path, monkeypatch):
    probe = RustDOSProbe(sys.executable, tmp_path)
    calls = []

    def record(method, path, *, timeout):
        calls.append((method, path, timeout))
        return {"count": 8}

    monkeypatch.setattr(probe, "_json_request", record)
    for after in (True, False, None, -1, 1.0, "1&count=1", 2**64):
        with pytest.raises(RustDOSProbeError, match="after"):
            probe.frames(after=after)
    assert probe.frames(after=7, timeout=3.5) == {"count": 8}
    assert calls == [("GET", "/api/frames?after=7", 3.5)]


def _endpoint(probe, reason, mode):
    status = probe.status()
    registers = probe.registers()
    assert status["paused"] and status["stop"]["reason"] == reason
    assert status["state_seq"] == registers["state_seq"]
    assert status["cpu_mode"] == mode and status["cycles_per_ms"] == 10000
    assert status["program"].upper() == "LOOP.COM"
    keys = "cs ds es ss fs gs eax ebx ecx edx edi esi ebp esp eflags eip".split()
    return dict(icount=status["icount"], guest_ns=status["activity"]["emulated_ns"],
                registers={key: registers[key] for key in keys})


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires stock Rust-DOS")
@pytest.mark.parametrize("real_mode", [False, True])
def test_stock_profile_preserves_guest_endpoints(tmp_path, real_mode):
    (tmp_path / "LOOP.COM").write_bytes(bytes.fromhex("40 43 ebfc"))
    mode = "real" if real_mode else "v86"
    trials = []
    for launch in (None, 1000):
        with RustDOSProbe(os.environ["RUST_DOS_BIN"], tmp_path, deterministic=True,
                          real_mode=real_mode, launch_fast_ms=launch) as probe:
            args = probe.process.args
            assert ("--game" in args) == (launch is not None)
            assert ("--no-config" in args) == (not real_mode and launch is None)
            probe.wait_ready(timeout=5)
            probe.start_program("LOOP.COM")
            before = _endpoint(probe, "program_start", mode)
            start = probe.frames(after=0)["count"]
            target = before["guest_ns"] // 1_000_000 + 120
            op = probe._json_request("POST", "/api/control/resume", {"until_ms": target},
                                     timeout=5)["op"]
            done = probe._json_request("GET", f"/api/control/wait?op={op}&timeout_ms=5000",
                                       timeout=6)
            assert done["op"] == op and done["reason"] == "time"
            after = _endpoint(probe, "time", mode)
            frames = probe.frames(after=start)
        assert probe.returncode == 0
        assert not probe.log_path.parent.exists()
        assert after["guest_ns"] >= target * 1_000_000
        assert after["icount"] > before["icount"]
        assert frames["count"] > start and frames["end_ms"]
        trials.append((before, after))
    assert trials[0] == trials[1]
