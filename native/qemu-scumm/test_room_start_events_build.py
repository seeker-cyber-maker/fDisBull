"""Run the START event contract against the real transaction journal."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def test_room_start_partial_event_contract():
    base = Path(__file__).resolve().parent
    src = base / "overlay/target/scumm"
    strip = "-Wl,-dead_strip" if sys.platform == "darwin" else "-Wl,--gc-sections"
    with tempfile.TemporaryDirectory(prefix="scumm-room-start-events-") as tmp:
        binary = Path(tmp) / "test_room_start_events"
        subprocess.run([os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Wextra", "-Werror",
                        "-pedantic", "-fsanitize=address,undefined", "-ffunction-sections",
                        "-fdata-sections", "-I", str(base), "-I", str(src),
                        str(base / "test_room_start_events.c"), str(src / "room_start_events.c"),
                        str(src / "transaction.c"), strip, "-o", str(binary)], check=True)
        subprocess.run([str(binary)], check=True)
