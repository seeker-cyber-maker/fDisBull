"""Exchange live mode 13h PNGs between DOSBox-X and the native Rust-DOS fork."""
import os

import pytest

from fdisbull.project import Project
from fdisbull.z_controller import FrameExpectationError, ZController


DOSBOX = os.environ.get("FDISBULL_DOSBOX")
PROGRAM = bytes.fromhex(
    "b81300 cd10 b800a0 8ec0 "  # BIOS mode 13h, ES = A000h
    "26c70610100f0f "           # white pixels at (272, 12) and (273, 12)
    "30e4 cd16 "                # wait for one BIOS key
    "26c606111000 ebfe"         # erase only the second pixel and spin
)


@pytest.mark.parametrize("native", [False, True], ids=["ordinary", "fork"])
@pytest.mark.parametrize("real", [True, False], ids=["real", "v86"])
def test_live_vga_reference_exchange(tmp_path, native, real):
    rust_bin = os.environ.get("FDISBULL_NATIVE_RUST_DOS_BIN" if native else "RUST_DOS_BIN")
    if not (DOSBOX and rust_bin):
        pytest.skip("requires DOSBox-X and the selected Rust-DOS debugger")
    actions = tmp_path / "actions.py"
    actions.write_text("ACTIONS = {}\n")

    def controller(executable, backend, **options):
        game = tmp_path / backend
        game.mkdir()
        binary = game / "DOTS.COM"
        binary.write_bytes(PROGRAM)
        db = tmp_path / (backend + ".fdb")
        with Project.create(db, binary, image="com") as project:
            project.analyze()
        return ZController.open(db, executable, game, actions, debugger_options=dict(backend=backend, **options))

    with (controller(DOSBOX, "dosbox") as dos,
          controller(rust_bin, "rust-dos", deterministic=True, native_extensions=native, real_mode=real) as rust):
        for ctx in (dos.ctx, rust.ctx):
            assert ctx.run(guest_ms=250, fast_forward=False)["outcome"] == "guest_time"
        dos_png = dos.ctx.frame(output="dos.png")["path"]
        rust_png = rust.ctx.frame(output="rust.png")["path"]
        box = [271, 11, 275, 14]

        with pytest.raises(FrameExpectationError) as default:
            rust.ctx.expect_frame(dos_png, box)
        assert default.value.diagnostic["reason"] == "image_size_mismatch"

        for ctx, reference, source, target in ((rust.ctx, dos_png, 1, 2), (dos.ctx, rust_png, 2, 1)):
            result = ctx.expect_frame(reference, box, comparison="mode13h-rgb6")
            assert result["matched"] and result["different_pixels"] == 0
            assert result["reference_size"] == [320 * source, 200 * source]
            assert result["frame_size"] == [320 * target, 200 * target]
            assert (result["reference_scale"], result["frame_scale"]) == (source, target)
            # White expands to 255 in DOSBox-X and 252 in Rust-DOS.
            assert result["rgb8_different_pixels"] == 2
            assert result["first_rgb8_difference"]["cell"] == [272, 12] and result["first_difference"] is None
            with pytest.raises(FrameExpectationError) as strict:
                ctx.expect_frame(reference, box, comparison="mode13h-rgb8")
            assert strict.value.diagnostic["reason"] == "pixel_mismatch"
            assert strict.value.diagnostic["different_pixels"] == 2

        for ctx, reference in [(rust.ctx, dos_png), (dos.ctx, rust_png)]:
            # The normal screenshot policy can advance the guest and erase
            # the second dot. A check at the current pause must bypass it.
            policy = ctx.d.screenshot_hooks({"pre": [{"op": "run", "guest_ms": 250, "fast_forward": False}]})
            ctx.d.keyboard_press("a")
            still = ctx.expect_frame(reference, box, comparison="mode13h-rgb6")
            assert still["matched"] and still["frame"]["hooks"] is False
            assert ctx.d.screenshot_hooks()["id"] == policy["id"]
            ctx.frame()
            with pytest.raises(FrameExpectationError) as changed:
                ctx.expect_frame(reference, box, comparison="mode13h-rgb6")
            assert changed.value.diagnostic["reason"] == "pixel_mismatch"
            assert changed.value.diagnostic["different_pixels"] == 1
            assert changed.value.diagnostic["first_difference"]["cell"] == [273, 12]
            assert ctx.expect_frame(reference, [272, 12, 273, 13], comparison="mode13h-rgb6")["matched"]
