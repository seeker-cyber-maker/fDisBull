"""Opt-in VGA pointer replay on an authored DOS COM guest."""
import os
from struct import pack

import pytest

from fdisbull.project import Project


# Mode 13h drawing pad. Record the press count or mask and INT 33h
# position at DS:0102, then paint the corresponding pixel red.
def pad(poll):
    return bytes.fromhex(
        "eb 08 00 00 00 00 00 00 ff ff "  # skip BX, CX, DX and current mask
        "b8 13 00 cd 10 31 c0 cd 33 "  # VGA mode 13h, reset mouse
        "b8 00 a0 8e c0 "  # ES = A000
        f"{poll} "
        "89 1e 02 01 89 0e 04 01 89 16 06 01 "  # latch BX, CX, DX
        "89 d0 bf 40 01 f7 e7 d1 e9 01 c8 89 c7 "  # DI = y * 320 + x / 2
        "26 c6 05 04 "  # paint once
        "b8 03 00 cd 33 89 1e 08 01 eb f5"  # keep reporting current button mask
    )


PAD = pad("31 db b8 05 00 cd 33 85 db 74 f5")  # INT 33h AX=5, left press count
HELD = pad("b8 03 00 cd 33 85 db 74 f7")  # INT 33h AX=3, current button mask


@pytest.mark.parametrize("held", [False, True], ids=["press-count", "held-button"])
@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
def test_native_pointer_checkpoint_replay(tmp_path, held):
    from PIL import Image

    game = tmp_path / "game"
    game.mkdir()
    path = game / "PAD.COM"
    path.write_bytes(HELD if held else PAD)
    with Project.create(tmp_path / "pad.fdb", path, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos") as session:
            def advance():
                assert session.run(guest_ms=250, timeout_ms=4000)["outcome"] == "guest_time"

            def capture(name):
                frame = session.screenshot(name)
                output = tmp_path / name
                project.debug_export(frame["artifact"], output)
                with Image.open(output) as png:
                    return png.convert("RGB")

            advance()
            before = capture("before.png")
            assert before.size == (640, 400) and before.getbbox() is None
            checkpoint = session.save_state()["artifact"]

            def draw(name, x, y):
                assert session.memory("1000:0102", length=6)["hex"] == "000000000000"
                if held:
                    down = session.mouse_down(x, y)
                    assert down["delivered"]
                    try:
                        advance()
                        assert session.memory("1000:0108", length=2)["hex"] == "0100"
                    finally:
                        session.mouse_up(down["lease"])
                else:
                    assert session.click(x, y)["delivered"]
                advance()
                pixels = capture(name)
                # Each mode 13h pixel fills a 2x2 block in the captured frame.
                assert pixels.getbbox() == (x, y, x + 2, y + 2)
                expected = pack("<HHHH", 1, x, y // 2, 0)
                assert session.memory("1000:0102", length=8)["hex"] == expected.hex()
                red, green, blue = pixels.getpixel((x, y))
                assert red > 100 and green < 30 and blue < 30
                return pixels.tobytes()

            first = draw("first.png", 74, 40)
            session.load_state(checkpoint)
            assert draw("replay.png", 74, 40) == first
            session.load_state(checkpoint)
            assert draw("alternate.png", 546, 352) != first
