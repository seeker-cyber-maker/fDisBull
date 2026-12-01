"""Strict and sanitized portable test for the isolated object inventory adapter."""
import os
from pathlib import Path
import subprocess
import tempfile


def test_object_inventory_headless_c11_sanitized():
    source = Path(__file__).resolve().parent
    compiler = os.environ.get("CC", "cc")
    with tempfile.TemporaryDirectory(prefix="scumm-object-inventory-headless-") as tmp:
        binary = Path(tmp) / "object-inventory-headless"
        subprocess.run([
            compiler, "-std=c11", "-Wall", "-Wextra", "-Werror", "-pedantic",
            "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
            "-I", str(source / "overlay/target/scumm"),
            str(source / "overlay/target/scumm/object_inventory_headless.c"),
            str(source / "overlay/target/scumm/object_visual_dirty.c"),
            str(source / "overlay/target/scumm/object_context.c"),
            str(source / "overlay/target/scumm/object_inventory_logic.c"),
            str(source / "test_object_inventory_headless.c"), "-o", str(binary),
        ], check=True)
        subprocess.run([str(binary)], check=True)
