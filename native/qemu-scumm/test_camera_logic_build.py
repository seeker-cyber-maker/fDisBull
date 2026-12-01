"""Compile and run the pinned early-camera fixture under C11 sanitizers."""
import os
from pathlib import Path
import subprocess
import tempfile


def test_camera_logic_c11_sanitized():
    source = Path(__file__).resolve().parent
    compiler = os.environ.get("CC", "cc")
    with tempfile.TemporaryDirectory(prefix="scumm-camera-") as tmp:
        for fixture in ("test_camera_logic.c", "test_camera_trace.c"):
            binary = Path(tmp) / Path(fixture).stem
            subprocess.run([
                compiler, "-std=c11", "-Wall", "-Wextra", "-Werror", "-pedantic",
                "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
                "-I", str(source / "overlay/target/scumm"),
                str(source / "overlay/target/scumm/camera_logic.c"),
                str(source / fixture), "-o", str(binary),
            ], check=True)
            subprocess.run([str(binary)], check=True)
