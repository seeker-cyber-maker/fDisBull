import os
from pathlib import Path
import subprocess
import sys
import tempfile


def test_room_continuation_sanitized():
    base = Path(__file__).resolve().parent
    src = base / 'overlay/target/scumm'
    strip = '-Wl,-dead_strip' if sys.platform == 'darwin' else '-Wl,--gc-sections'
    with tempfile.TemporaryDirectory(prefix='scumm-room-cont-') as tmp:
        binary = Path(tmp) / 'test'
        sources = ('room_continuation.c', 'room_continuation_callsite.c', 'room_lifecycle.c', 'source_view.c', 'full_runtime.c', 'early.c')
        subprocess.run([os.environ.get('CC', 'cc'), '-std=c11', '-Wall', '-Wextra', '-Werror', '-pedantic', '-fsanitize=address,undefined', '-ffunction-sections', '-fdata-sections', '-I', str(base), '-I', str(src), str(base / 'test_room_continuation.c'), *(str(src / s) for s in sources), strip, '-o', str(binary)], check=True)
        subprocess.run([str(binary)], check=True)
