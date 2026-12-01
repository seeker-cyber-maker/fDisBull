"""Compile the dialog reset preflight against the real audio authority."""
import os
from pathlib import Path
import subprocess
import tempfile

def test_dialog_reset_guard_sanitized():
    root = Path(__file__).resolve().parent
    overlay = root / 'overlay/target/scumm'
    with tempfile.TemporaryDirectory(prefix='scumm-dialog-reset-') as tmp:
        binary = Path(tmp) / 'test'
        subprocess.run([os.environ.get('CC', 'cc'), '-std=c11', '-Wall', '-Wextra', '-Werror', '-pedantic', '-fsanitize=address,undefined', '-fno-omit-frame-pointer', '-I', str(overlay), *[str(overlay / n) for n in ('dialog_reset_guard.c', 'audio_talk_idle.c', 'audio_headless.c', 'audio_logic.c')], str(root / 'test_dialog_reset_guard.c'), '-o', str(binary)], check=True)
        subprocess.run([str(binary)], check=True)
