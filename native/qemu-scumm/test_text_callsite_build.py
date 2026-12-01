"""Build the same-dispatch text callsite verifier against the real decoder."""
from pathlib import Path
import subprocess
import sys
import tempfile


def test_text_callsite_sanitized():
    base = Path(__file__).resolve().parent
    source = base / "overlay/target/scumm"
    dead_strip = "-Wl,-dead_strip" if sys.platform == "darwin" else "-Wl,--gc-sections"
    with tempfile.TemporaryDirectory(prefix="scumm-text-callsite-") as tmp:
        binary = Path(tmp) / "text-callsite"
        subprocess.run([
            "cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-pedantic",
            "-fsanitize=address,undefined", "-ffunction-sections", "-fdata-sections",
            "-I", str(base), "-I", str(source), str(base / "test_text_callsite.c"),
            str(source / "text_callsite.c"), str(source / "full_runtime.c"),
            str(source / "early.c"), dead_strip, "-o", str(binary),
        ], check=True)
        subprocess.run([str(binary)], check=True)
