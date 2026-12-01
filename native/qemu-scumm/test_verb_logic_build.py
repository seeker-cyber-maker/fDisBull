"""Build the isolated verb state planner with strict C11 sanitizers."""
import os
from pathlib import Path
import subprocess
import tempfile


def test_verb_logic_c11_sanitized():
    source = Path(__file__).resolve().parent
    compiler = os.environ.get("CC", "cc")
    with tempfile.TemporaryDirectory(prefix="scumm-verb-logic-") as tmp:
        binary = Path(tmp) / "verb-logic"
        subprocess.run([
            compiler, "-std=c11", "-Wall", "-Wextra", "-Werror", "-pedantic",
            "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
            "-I", str(source / "overlay/target/scumm"),
            str(source / "overlay/target/scumm/verb_logic.c"),
            str(source / "test_verb_logic.c"), "-o", str(binary),
        ], check=True)
        subprocess.run([str(binary)], check=True)
