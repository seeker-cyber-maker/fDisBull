"""Exercise intrinsic callsite identity and live room checks."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def test_intrinsic_callsite_c11_sanitized():
    base = Path(__file__).resolve().parent
    src = base / "overlay/target/scumm"
    strip = "-Wl,-dead_strip" if sys.platform == "darwin" else "-Wl,--gc-sections"
    with tempfile.TemporaryDirectory(prefix="scumm-intrinsic-callsite-") as tmp:
        binary = Path(tmp) / "intrinsic-callsite"
        subprocess.run([
            os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Wextra", "-Werror", "-pedantic",
            "-fsanitize=address,undefined", "-ffunction-sections", "-fdata-sections",
            "-I", str(base), "-I", str(src), str(base / "test_object_intrinsic_callsite.c"),
            *(str(src / n) for n in ("object_intrinsic_callsite.c", "full_runtime.c", "early.c")),
            strip, "-o", str(binary),
        ], check=True)
        subprocess.run([str(binary)], check=True)
