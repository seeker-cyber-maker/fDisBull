"""Strict portable intrinsic state and dirty-region transaction checks."""
import os
from pathlib import Path
import subprocess
import tempfile


def test_object_visual_intrinsic_c11_sanitized():
    base = Path(__file__).resolve().parent
    src = base / "overlay/target/scumm"
    with tempfile.TemporaryDirectory(prefix="scumm-intrinsic-") as tmp:
        binary = Path(tmp) / "intrinsic"
        subprocess.run([
            os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Wextra", "-Werror", "-pedantic",
            "-fsanitize=address,undefined", "-fno-omit-frame-pointer", "-I", str(src),
            *(str(src / n) for n in ("object_visual_intrinsic.c", "object_visual_dirty.c", "object_logic.c", "ui_context.c")),
            str(base / "test_object_visual_intrinsic.c"), "-o", str(binary),
        ], check=True)
        subprocess.run([str(binary)], check=True)
