"""Compile source-bound object-context fixtures under strict C11 + sanitizers."""
import os
from pathlib import Path
import subprocess
import tempfile


def _compile_run(files, include, name):
    source = Path(__file__).resolve().parent
    compiler = os.environ.get("CC", "cc")
    with tempfile.TemporaryDirectory(prefix=f"{name}-") as tmp:
        binary = Path(tmp) / name
        subprocess.run([
            compiler, "-std=c11", "-Wall", "-Wextra", "-Werror", "-pedantic",
            "-fsanitize=address,undefined", "-fno-omit-frame-pointer", "-I", str(include),
            *(str(source / file) for file in files), "-o", str(binary),
        ], check=True)
        subprocess.run([str(binary)], check=True)


def test_object_inventory_logic_c11_sanitized():
    scumm = Path(__file__).resolve().parent / "overlay/target/scumm"
    _compile_run([
        "overlay/target/scumm/object_inventory_logic.c",
        "test_object_inventory_logic.c",
    ], scumm, "object-inventory-logic")


def test_object_context_c11_sanitized():
    scumm = Path(__file__).resolve().parent / "overlay/target/scumm"
    _compile_run([
        "overlay/target/scumm/object_inventory_logic.c",
        "overlay/target/scumm/object_context.c",
        "test_object_context.c",
    ], scumm, "object-context")


def test_object_context_alias_c11_sanitized():
    scumm = Path(__file__).resolve().parent / "overlay/target/scumm"
    _compile_run([
        "overlay/target/scumm/object_inventory_logic.c",
        "overlay/target/scumm/object_context.c",
        "test_object_context_alias.c",
    ], scumm, "object-context-alias")
