"""Check canonical same-room callsite and committed observer provenance."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def test_room_same_load_callsite_c11_sanitized():
    base = Path(__file__).resolve().parent
    src = base / "overlay/target/scumm"
    strip = "-Wl,-dead_strip" if sys.platform == "darwin" else "-Wl,--gc-sections"
    with tempfile.TemporaryDirectory(prefix="scumm-room-load-callsite-") as tmp:
        binary = Path(tmp) / "room-load-callsite"
        subprocess.run([
            os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Wextra", "-Werror", "-pedantic",
            "-fsanitize=address,undefined", "-ffunction-sections", "-fdata-sections",
            "-I", str(base), "-I", str(src), str(base / "test_room_same_load_callsite.c"),
            *(str(src / n) for n in ("room_same_load_callsite.c", "room_same_load.c", "room_same_load_events.c", "room_lifecycle.c", "transaction.c", "source_view.c", "full_runtime.c", "early.c")),
            strip, "-o", str(binary),
        ], check=True)
        subprocess.run([str(binary)], check=True)
