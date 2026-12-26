"""Viewer receipt and lifecycle tests. Only the opt-in integration maps a window."""
import os
import subprocess
import sys

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_backend import RustDOSSession
from fdisbull.rust_dos_viewer import RustDOSViewer
from test_rust_dos_draw_steps import PAINT


def test_closed_viewer_cannot_invalidate_a_completed_capture():
    class Closed:
        def present(self, meta, rgb, *, timeout):
            raise ValueError("spectator closed")

    session = RustDOSSession.__new__(RustDOSSession)
    session._viewer = Closed()
    session.closed = False
    session._viewer_error = None
    capture = ({"width": 1, "height": 1}, bytes(3))
    assert session._present_paused(capture) == {"viewer_error": "spectator closed"}
    assert session._present_paused(capture) == {}
    assert session._viewer_error == "spectator closed" and not session.closed


@pytest.mark.skipif(os.name != "posix", reason="POSIX viewer")
@pytest.mark.parametrize("display", ["", "localhost:10.0", "remote:0"])
def test_viewer_rejects_missing_or_remote_display(monkeypatch, display):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("DISPLAY", display)
    with pytest.raises(ValueError, match="local mapped display"):
        RustDOSViewer()


@pytest.mark.skipif(os.name != "posix", reason="POSIX viewer")
@pytest.mark.parametrize("stall", [True, False])
def test_unconfirmed_viewer_reaped(monkeypatch, stall):
    monkeypatch.setenv("DISPLAY", ":0")
    spawn = subprocess.Popen
    children = []

    def fake_child(args, **kwargs):
        program = "import time; time.sleep(8)" if stall else "print('{}')"
        child = spawn([sys.executable, "-I", "-S", "-c", program], **kwargs)
        children.append(child)
        return child

    monkeypatch.setattr(subprocess, "Popen", fake_child)
    with pytest.raises(ValueError, match="timed out" if stall else "did not confirm"):
        RustDOSViewer(timeout=0.1 if stall else 5)
    child, = children
    assert child.returncode is not None
    assert child.stdin.closed and child.stdout.closed


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN") or os.environ.get("FDISBULL_TEST_RUST_DOS_VIEWER") != "1",
                    reason="requires RUST_DOS_BIN and FDISBULL_TEST_RUST_DOS_VIEWER=1 (maps a window)")
def test_native_viewer_receives_paused_vga_and_closes(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    path = game / "COLOR.COM"
    # Mode 13h, fill all VGA pixels with palette index 4 and spin.
    path.write_bytes(bytes.fromhex("b8 13 00 cd 10 b8 00 a0 8e c0 31 ff b8 04 04 b9 00 7d fc f3 ab eb fe"))
    with Project.create(tmp_path / "color.fdb", path, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos",
                              window=True, deterministic=True) as session:
            viewer = session._viewer
            initial = session.metadata["viewer"]
            assert initial["mapped"] and initial["presentations"] == 1
            assert initial["pid"] != session.probe.process.pid
            assert initial["watch_only"] and initial["guest_input"] is False
            assert initial["frame_sha256"] == session.frame_probe([])["frame_sha256"]
            assert session.run(guest_ms=250, timeout_ms=5000)["outcome"] == "guest_time"
            receipt = session.status()["viewer"]
            sample = session.frame_probe([[0, 0], [319, 199]])
            assert receipt["presentations"] > 1 and receipt["mapped"]
            assert initial["frame_sha256"] != receipt["frame_sha256"] == sample["frame_sha256"]
            for pixel in sample["samples"]:
                red, green, blue = pixel["rgb"]
                assert red > 0 and green == blue == 0
        assert session.probe.process.poll() is not None
        assert viewer.status()["reaped"] and viewer.process.returncode == 0
        assert viewer.close()["mapped"] is False


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN") or os.environ.get("FDISBULL_TEST_RUST_DOS_VIEWER") != "1",
                    reason="requires RUST_DOS_BIN and FDISBULL_TEST_RUST_DOS_VIEWER=1 (maps a window)")
def test_viewer_tracks_the_last_stepped_frame_once(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    path = game / "PAINT.COM"
    path.write_bytes(PAINT)
    with Project.create(tmp_path / "paint.fdb", path, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos",
                              window=True, deterministic=True) as session:
            viewer = session._viewer
            initial = session.status()["viewer"]
            report = session.advance_frames(3, sampling="step", max_steps=64, timeout_ms=30000)
            final = session.status()["viewer"]
            digest = report["frames"][-1]["frame_sha256"]
            assert final["mapped"] and final["watch_only"]
            assert initial["presentations"] + 1 == final["presentations"]
            assert initial["frame_sha256"] != final["frame_sha256"] == digest
            assert session.frame_probe([])["frame_sha256"] == digest
        assert session.probe.process.poll() is not None
        assert viewer.status()["reaped"] and viewer.process.returncode == 0
