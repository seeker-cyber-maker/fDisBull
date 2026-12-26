"""Original DOS COM boundary checks with and without the EMS monitor."""
import hashlib
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_backend import RustDOSSession
from fdisbull.rust_dos_boundary import advance, observe
from fdisbull.rust_dos_probe import RustDOSProbe, RustDOSProbeError


@pytest.mark.parametrize("value", [0, 1, None, "false"])
def test_real_mode_is_boolean(tmp_path, value):
    with pytest.raises(RustDOSProbeError, match="real_mode must be boolean"):
        RustDOSProbe(sys.executable, tmp_path, real_mode=value)
    with pytest.raises(ValueError, match="real_mode must be boolean"):
        RustDOSSession(None, sys.executable, tmp_path, real_mode=value)


def test_private_config_not_written_to_guest_mount(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    with pytest.raises(RustDOSProbeError, match="outside game_dir"):
        RustDOSProbe(sys.executable, tmp_path, real_mode=True).start()
    assert not list(tmp_path.iterdir())


def test_private_config_cleanup_on_failed_spawn(tmp_path, monkeypatch):
    paths = []

    def fail(args, **kwargs):
        paths.append(Path(args[args.index("--config") + 1]))
        assert "--no-config" not in args
        assert paths[-1].read_text() == "[emulator]\nems=false\n"
        assert paths[-1].parent.name == hashlib.sha256(paths[-1].read_bytes()).hexdigest()
        raise OSError("launch failed")

    monkeypatch.setattr(subprocess, "Popen", fail)
    probe = RustDOSProbe(sys.executable, tmp_path, real_mode=True, log_path=tmp_path / "custom.log")
    with pytest.raises(RustDOSProbeError, match="launch failed"):
        probe.start()
    assert not paths[0].parent.parent.exists()


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires stock Rust-DOS")
def test_real_mode_cold_text_and_rgb_are_independent_of_private_directory(tmp_path):
    # Without a stable configuration path suffix the shell displays the
    # session's random directory name before the first guest instruction.
    game = tmp_path / "guest"
    game.mkdir()
    binary = game / "WAIT.COM"
    binary.write_bytes(bytes.fromhex("fb f4 40 ebfc"))
    folders, observations = [], []
    with Project.create(tmp_path / "text.fdb", binary, image="com") as project:
        for fast in (False, True):
            with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos",
                                  deterministic=True, real_mode=True) as session:
                probe = session.probe
                folders.append(Path(probe._session_directory.name))
                assert session.status()["icount"] == 0
                text = session.screen_text()["text"]
                frame = session.frame_probe([])["frame_sha256"]
                assert folders[-1].name not in text
                result = session.run(guest_ms=1000, fast_forward=fast, timeout_ms=20000)
                assert result["outcome"] == "guest_time"
                if fast:
                    assert result["acceleration"]["method"] == "profile_worker"
                assert session.screen_text()["text"] == text
                assert session.frame_probe([])["frame_sha256"] == frame
                observations.append((text, frame, session.status()["icount"]))
            assert not folders[-1].exists()
    assert folders[0] != folders[1] and observations[0] == observations[1]
    assert list(game.iterdir()) == [binary]


@pytest.mark.parametrize("mode", ["v86", None])
def test_unconfirmed_real_entry_rejected(tmp_path, monkeypatch, mode):
    probe = RustDOSProbe(sys.executable, tmp_path, deterministic=True, real_mode=True)
    monkeypatch.setattr(probe, "_json_request", lambda *a, **kw: {"ok": True})
    monkeypatch.setattr(probe, "wait_for_pause", lambda **kw: dict(
        paused=True, cpu_mode=mode, state_seq=1, stop_seq=1,
        stop=dict(reason="program_start"), program="REAL.COM"))
    monkeypatch.setattr(probe, "registers", lambda **kw: dict(
        system=dict(mode=mode, code32=False), state_seq=1, stop_seq=1))
    with pytest.raises(RustDOSProbeError, match="confirm real mode"):
        probe.start_program("REAL.COM")


@pytest.mark.parametrize("real_mode,deterministic", [(False, True), (True, True), (True, False)])
def test_native_dos_boundary_data_and_rewind(tmp_path, real_mode, deterministic):
    if not os.environ.get("RUST_DOS_BIN"):
        pytest.skip("requires RUST_DOS_BIN")
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "REAL.COM"
    binary.write_bytes(bytes.fromhex(
        "b8 56 34 "     # MOV AX,3456h
        "a3 20 01 "     # MOV [0120h],AX
        "8b 1e 20 01 "  # MOV BX,[0120h]
        "43 41 eb fe"   # INC BX / INC CX / loop
    ).ljust(34, b"\0"))
    options = {"real_mode": True} if real_mode else {}
    with Project.create(tmp_path / "real.fdb", binary, image="com") as project:
        project.analyze(max_instructions=12)
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos",
                              deterministic=deterministic, **options) as session:
            mode = "real" if real_mode else "v86"
            timing = "deterministic" if deterministic else "debug"
            profile = f"rust-dos-{timing}-v1" + ("-real" if real_mode else "")
            assert session.metadata["runtime_profile"] == profile
            assert session.metadata["real_mode"] is real_mode
            assert session.metadata["capabilities"]["real_mode_requested"] is real_mode
            args = session.probe.process.args
            assert ("--no-config" in args) is not real_mode
            assert ("--config" in args) is real_mode
            if real_mode:
                config = Path(args[args.index("--config") + 1])
                assert config.is_file() and game not in config.parents
            before = observe(session)
            assert before["cpu_mode"] == session.registers()["native_cpu_mode"] == mode
            assert before["static_bytes_verified"] and before["execution_bytes"] == "b85634"
            assert advance(session, before, timeout_ms=5000)["reason"] == "step"
            assert session.registers()["ax"] == "3456"
            point = session.breakpoint("1000:0120", access="rw", length=2)
            for access, ip, old in [("w", "0106", "0000"), ("r", "010A", "5634")]:
                result = session.run(timeout_ms=5000)
                assert result["breakpoint_id"] == point["breakpoint_id"]
                assert session.registers()["ip"].upper() == ip
                data = result["stop_reason"]["data_access"]
                assert data["access"] == access and not data["hardware_bus_observed"]
                assert (data["before_hex"], data["after_hex"]) == (old, "5634")
            session.delete_breakpoint(point)
            session.rewind_start(max_steps=2)
            assert session.rewind_record(2)["cursor"] == 2
            assert session.registers()["bx"] == "3457"
            assert session.rewind(2)["cursor"] == 0
            assert session.registers()["ip"].upper() == "010A"
            assert session.registers()["bx"] == "3456"
            assert observe(session)["cpu_mode"] == mode
        if real_mode:
            assert not config.parent.exists()
