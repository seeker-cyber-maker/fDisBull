"""Rust-DOS executable names that collide with shell commands."""

import hashlib
import os
import sys

import pytest

from fdisbull.dos_launch import guest_name as dos_guest_name
from fdisbull.project import Project
from fdisbull.rust_dos_launch import guest_name


PROGRAM = bytes.fromhex("b8 2a 4c cd 21")  # Return DOS exit code 42.
DIGEST = hashlib.sha256(PROGRAM).hexdigest()


def test_dos_shell_commands_use_the_appropriate_alias_table():
    assert dos_guest_name("EXIT.COM", DIGEST, "COM") == f"FB{DIGEST[:6].upper()}.COM"
    assert dos_guest_name("attrib.exe", DIGEST, "MZ") != "attrib.exe"
    assert guest_name("attrib.exe", DIGEST, "MZ") == "attrib.exe"
    assert dos_guest_name("MIXER.COM", DIGEST, "COM") == "MIXER.COM"
    assert guest_name("MIXER.COM", DIGEST, "COM") != "MIXER.COM"
    assert guest_name("eXit.Com", DIGEST, "COM") == f"FB{DIGEST[:6].upper()}.COM"
    assert guest_name("dir.exe", DIGEST, "MZ") == f"FB{DIGEST[:6].upper()}.EXE"
    for name in ("MODE.COM", "CONFIG.EXE", "EXIT2.COM", "DIRTY.EXE"):
        assert guest_name(name, DIGEST, "MZ") == name
    for name in ("long file.com", "echo &.com", "game.exe", "a/b.com"):
        assert guest_name(name, DIGEST, "COM") == dos_guest_name(name, DIGEST, "COM") != name


def test_alias_collision_preserves_existing_file(tmp_path, monkeypatch):
    game = tmp_path / "game"
    game.mkdir()
    path = game / "EXIT.COM"
    path.write_bytes(PROGRAM)
    existing = game / guest_name(path.name, DIGEST, "COM").lower()
    existing.write_bytes(b"keep")

    def unexpected_start(self):
        pytest.fail("Alias collision must be caught before starting the emulator")

    monkeypatch.setattr("fdisbull.rust_dos_probe.RustDOSProbe.start", unexpected_start)
    with Project.create(tmp_path / "exit.fdb", path, image="com") as project:
        with pytest.raises(ValueError, match="alias collides"):
            project.debugger(sys.executable, game, backend="rust-dos")
    assert existing.read_bytes() == b"keep"
    assert path.read_bytes() == PROGRAM


@pytest.mark.skipif(not os.environ.get("FDISBULL_DOSBOX"), reason="requires the paired DOSBox-X debugger")
@pytest.mark.parametrize("name", ["Dir.Com", "Attrib.COM", "Exit2.COM"])
def test_dosbox_shell_command_preserves_original_target(tmp_path, name):
    game = tmp_path / "game"
    game.mkdir()
    path = game / name
    path.write_bytes(PROGRAM)
    identity = path.stat().st_ino
    with Project.create(tmp_path / "launch.fdb", path, image="com") as project:
        with project.debugger(os.environ["FDISBULL_DOSBOX"], game, backend="dosbox") as session:
            meta = session.metadata
            assert meta["target_aliased"] == (name != "Exit2.COM")
            assert meta["source_filename"] == name
            assert (game / meta["target"]).read_bytes() == PROGRAM
            stop = session.run(timeout_ms=5000)
            assert stop["outcome"] == "guest_exit" and stop["stop"]["exit_code"] == 42
    assert list(game.iterdir()) == [path]
    assert path.stat().st_ino == identity and path.read_bytes() == PROGRAM


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
@pytest.mark.parametrize("name", ["EXIT.COM", "Dir.Com", "MODE.COM", "CONFIG.COM"])
def test_native_shell_command_launch(tmp_path, name):
    game = tmp_path / "game"
    game.mkdir()
    path = game / name
    path.write_bytes(PROGRAM)
    original = path.stat().st_ino
    with Project.create(tmp_path / "game.fdb", path, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos",
                              boot_timeout_ms=10000) as session:
            assert session.target == guest_name(name, DIGEST, "COM")
            assert (game / session.target).read_bytes() == PROGRAM
            end = session.run(timeout_ms=4000)
            assert end["outcome"] == "guest_exit"
            assert end["status"]["stop"]["exit"]["code"] == 42
    assert list(game.iterdir()) == [path]
    assert path.stat().st_ino == original
    assert path.read_bytes() == PROGRAM
