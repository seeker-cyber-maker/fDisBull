"""Exercise the native elevation callsite against the canonical decoder."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def test_elevation_callsite_c11_sanitized():
    base = Path(__file__).resolve().parent
    src = base / "overlay/target/scumm"
    strip = "-Wl,-dead_strip" if sys.platform == "darwin" else "-Wl,--gc-sections"
    with tempfile.TemporaryDirectory(prefix="scumm-elevation-callsite-") as tmp:
        binary = Path(tmp) / "elevation-callsite"
        subprocess.run([
            os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Wextra", "-Werror", "-pedantic",
            "-fsanitize=address,undefined", "-ffunction-sections", "-fdata-sections",
            "-I", str(base), "-I", str(src), str(base / "test_actor_elevation_callsite.c"),
            *(str(src / name) for name in ("actor_elevation_callsite.c", "actor_elevation_context.c",
                                          "actor_query.c", "full_runtime.c", "early.c")),
            strip, "-o", str(binary),
        ], check=True)
        subprocess.run([str(binary)], check=True)
