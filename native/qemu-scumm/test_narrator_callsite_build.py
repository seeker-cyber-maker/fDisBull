"""Check narrator authority against the canonical decoder and live state."""
from pathlib import Path
import subprocess
import sys
import tempfile

def test_narrator_callsite_sanitized():
    root = Path(__file__).resolve().parent
    src = root / 'overlay/target/scumm'
    strip = '-Wl,-dead_strip' if sys.platform == 'darwin' else '-Wl,--gc-sections'
    with tempfile.TemporaryDirectory(prefix='scumm-narrator-callsite-') as tmp:
        binary = Path(tmp) / 'test'
        files = ('narrator_callsite.c', 'text_callsite.c', 'text_prepare.c', 'text_convert.c', 'text_logic.c', 'full_runtime.c', 'early.c')
        subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror', '-pedantic', '-fsanitize=address,undefined', '-ffunction-sections', '-fdata-sections', '-I', str(root), '-I', str(src), str(root / 'test_narrator_callsite.c'), *[str(src / n) for n in files], strip, '-o', str(binary)], check=True)
        subprocess.run([str(binary)], check=True)
