"""Compile genuine v1/v2 room OBCD verification fixtures with strict sanitizers."""
import os
from pathlib import Path
import subprocess
import tempfile


def test_object_room_source_c11_sanitized():
    source = Path(__file__).resolve().parent
    compiler = os.environ.get("CC", "cc")
    with tempfile.TemporaryDirectory(prefix="scumm-object-room-source-") as tmp:
        binary = Path(tmp) / "object-room-source"
        subprocess.run([
            compiler, "-std=c11", "-Wall", "-Wextra", "-Werror", "-pedantic",
            "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
            "-I", str(source / "overlay/target/scumm"),
            str(source / "overlay/target/scumm/object_room_source.c"),
            str(source / "test_object_room_source.c"), "-o", str(binary),
        ], check=True)
        subprocess.run([str(binary)], check=True)
