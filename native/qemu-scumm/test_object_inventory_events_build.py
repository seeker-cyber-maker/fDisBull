"""Verify ordered object inventory events under strict C11 sanitizers."""
import os
from pathlib import Path
import subprocess
import tempfile


def test_object_inventory_events_sanitized():
    source = Path(__file__).resolve().parent
    target = source / "overlay/target/scumm"
    with tempfile.TemporaryDirectory(prefix="scumm-inventory-events-") as tmp:
        binary = Path(tmp) / "inventory-events"
        subprocess.run([
            os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Wextra",
            "-Werror", "-pedantic", "-fsanitize=address,undefined",
            "-fno-omit-frame-pointer", "-I", str(source),
            str(source / "test_object_inventory_events.c"),
            str(target / "object_inventory_events.c"),
            str(target / "transaction.c"), "-o", str(binary),
        ], check=True)
        subprocess.run([str(binary)], check=True)
