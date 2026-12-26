"""Exchange planar DOS screens at the last logical dot of each mode."""

import os
import struct

import pytest

from fdisbull.project import Project
from fdisbull.z_controller import ZController


MODES = [(0x0D, 320, 200), (0x0E, 640, 200), (0x10, 640, 350), (0x12, 640, 480)]


def blue_dot(mode, width, height):
    # Set the BIOS mode, draw a blue dot in the bottom right corner,
    # wait for a key, erase the dot and wait again.
    position = b"\xb9" + struct.pack("<H", width - 1) + b"\xba" + struct.pack("<H", height - 1)
    draw = position + bytes.fromhex("31db b8010c cd10 30e4 cd16")
    erase = position + bytes.fromhex("31db b8000c cd10 30e4 cd16")
    return b"\xb8" + struct.pack("<H", mode) + b"\xcd\x10" + draw + erase + bytes.fromhex("b8004c cd21")


@pytest.mark.parametrize("mode,width,height", MODES)
@pytest.mark.parametrize("native", [False, True], ids=["stock", "fork"])
@pytest.mark.parametrize("real", [True, False], ids=["real", "v86"])
def test_live_planar_exchange(tmp_path, monkeypatch, mode, width, height, native, real):
    dosbox = os.environ.get("FDISBULL_DOSBOX")
    emulator = os.environ.get("FDISBULL_NATIVE_RUST_DOS_BIN" if native else "RUST_DOS_BIN")
    if not (dosbox and emulator):
        pytest.skip("requires DOSBox-X and the selected Rust-DOS debugger")
    if native:
        monkeypatch.setenv("RUST_DOS_DEBUG_VGA_RGB8", "1")
    else:
        monkeypatch.delenv("RUST_DOS_DEBUG_VGA_RGB8", raising=False)
    program = blue_dot(mode, width, height)
    actions = tmp_path / "actions.py"
    actions.write_text("ACTIONS = {}\n")

    def controller(exe, backend, **options):
        game = tmp_path / backend
        game.mkdir()
        binary = game / "DOT.COM"
        binary.write_bytes(program)
        database = tmp_path / (backend + ".fdb")
        with Project.create(database, binary, image="com") as project:
            project.analyze()
        return ZController.open(database, exe, game, actions,
                                debugger_options=dict(backend=backend, **options))

    box = [width - 3, height - 2, width, height]

    def check(owner, reference, bits, *, match):
        params = dict(reference=reference, box=box, comparison=f"mode{mode:02x}h-rgb{bits}")
        event = owner.handle(dict(verb="expect-frame", params=params))
        assert event["ok"] is match, event
        result = event["result"] if match else event["frame_expectation"]
        assert result["frame"]["hooks"] is False
        assert result["compared_pixels"] == 6
        assert result["different_pixels"] == int(not match)
        if not match:
            assert result["reason"] == "pixel_mismatch"
            assert result["first_difference"]["cell"] == [width - 1, height - 1]
        return result

    with (
        controller(dosbox, "dosbox") as dos,
        controller(emulator, "rust-dos", deterministic=True, native_extensions=native, real_mode=real) as rust,
    ):
        for owner in (dos, rust):
            assert owner.ctx.run(guest_ms=250, fast_forward=False)["outcome"] == "guest_time"
        reference = dos.ctx.frame(output="reference.png")["path"]
        observed = rust.ctx.frame(output="observed.png")["path"]
        video = rust.ctx.d.status()["video"]
        assert video["mode"] == mode
        if native:
            assert video["debug_vga_rgb8"] == {"requested": True, "active": True}
        else:
            assert "debug_vga_rgb8" not in video
        scaled = {0x0D: [2, 2], 0x0E: [1, 2]}.get(mode, [1, 1])
        for owner, source, left, right in (
            (rust, reference, [1, 1], scaled),
            (dos, observed, scaled, [1, 1]),
        ):
            before = owner.ctx.session_status()
            sample = check(owner, source, 6, match=True)
            assert sample["reference_scale_xy"] == left and sample["frame_scale_xy"] == right
            assert sample["rgb8_different_pixels"] == (0 if native else 1)
            check(owner, source, 8, match=native)
            assert owner.ctx.session_status() == before
            owner.ctx.session_press("a")
            assert owner.ctx.run(guest_ms=250, fast_forward=False)["outcome"] == "guest_time"
            mismatch = check(owner, source, 6, match=False)
            assert mismatch["first_difference"]["frame_rgb"] == [0, 0, 0]
            blue = 170 if owner is rust or native else 168
            assert mismatch["first_difference"]["reference_rgb"] == [0, 0, blue]
