import os
from pathlib import Path
import subprocess
import shlex
import tempfile


def test_room_exec_view_sanitized():
    base = Path(__file__).resolve().parent
    src = base / 'overlay/target/scumm'
    with tempfile.TemporaryDirectory(prefix='scumm-room-view-') as tmp:
        binary = Path(tmp) / 'test'
        subprocess.run([os.environ.get('CC', 'cc'), '-std=c11', '-Wall', '-Wextra', '-Werror', '-pedantic', '-fsanitize=address,undefined', '-I', str(base), '-I', str(src), str(base / 'test_room_exec_view.c'), str(src / 'room_exec_view.c'), str(src / 'source_view.c'), *shlex.split(subprocess.check_output(['pkg-config', '--cflags', '--libs', 'glib-2.0'], text=True)), '-o', str(binary)], check=True)
        subprocess.run([str(binary)], check=True)
