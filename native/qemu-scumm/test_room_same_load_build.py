"""Strict portable same-room LOADROOM state checks."""
import os
from pathlib import Path
import subprocess
import tempfile


def test_room_same_load_c11_sanitized():
    base = Path(__file__).resolve().parent
    src = base / "overlay/target/scumm"
    with tempfile.TemporaryDirectory(prefix="scumm-room-same-load-") as tmp:
        binary = Path(tmp) / "room-same-load"
        subprocess.run([
            os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Wextra", "-Werror", "-pedantic",
            "-fsanitize=address,undefined", "-fno-omit-frame-pointer", "-I", str(src),
            str(src / "room_same_load.c"), str(src / "room_lifecycle.c"),
            str(base / "test_room_same_load.c"), "-o", str(binary),
        ], check=True)
        subprocess.run([str(binary)], check=True)
