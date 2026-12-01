"""Compile the headless audio adapter against strict C11 and sanitizers."""
import os
from pathlib import Path
import subprocess
import tempfile


def test_audio_headless_c11_sanitized():
    source = Path(__file__).resolve().parent
    compiler = os.environ.get("CC", "cc")
    with tempfile.TemporaryDirectory(prefix="scumm-audio-headless-") as tmp:
        binary = Path(tmp) / "audio-headless"
        logic_binary = Path(tmp) / "audio-logic"
        flags = [
            compiler, "-std=c11", "-Wall", "-Wextra", "-Werror", "-pedantic",
            "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
            "-I", str(source / "overlay/target/scumm"),
        ]
        subprocess.run([
            *flags,
            str(source / "overlay/target/scumm/audio_headless.c"),
            str(source / "overlay/target/scumm/audio_logic.c"),
            str(source / "test_audio_headless.c"), "-o", str(binary),
        ], check=True)
        subprocess.run([
            *flags, str(source / "overlay/target/scumm/audio_logic.c"),
            str(source / "test_audio_logic.c"), "-o", str(logic_binary),
        ], check=True)
        subprocess.run([str(binary)], check=True)
        subprocess.run([str(logic_binary)], check=True)
