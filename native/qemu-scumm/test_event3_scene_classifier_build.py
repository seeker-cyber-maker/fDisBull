"""Check the decoded observation classifier against its prior behavior."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def test_event3_scene_classifier_c11_sanitized():
    base = Path(__file__).resolve().parent
    src = base / "overlay/target/scumm"
    strip = "-Wl,-dead_strip" if sys.platform == "darwin" else "-Wl,--gc-sections"
    with tempfile.TemporaryDirectory(prefix="scumm-scene-classifier-") as tmp:
        binary = Path(tmp) / "scene-classifier"
        subprocess.run([
            os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Wextra", "-Werror", "-pedantic",
            "-fsanitize=address,undefined", "-ffunction-sections", "-fdata-sections",
            "-I", str(base), "-I", str(src), str(base / "test_event3_scene_classifier.c"),
            *(str(src / name) for name in ("event3_scene.c", "full_runtime.c", "early.c", "full_resource_logic.c")),
            strip, "-o", str(binary),
        ], check=True)
        subprocess.run([str(binary)], check=True)
