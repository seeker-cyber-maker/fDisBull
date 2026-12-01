from pathlib import Path
import subprocess
import sys
import tempfile

def test_v0_bitvars_callsite():
    root = Path(__file__).resolve().parent
    src = root / 'overlay/target/scumm'
    strip = '-Wl,-dead_strip' if sys.platform == 'darwin' else '-Wl,--gc-sections'
    with tempfile.TemporaryDirectory(prefix='v0-bits-callsite-') as tmp:
        binary = Path(tmp) / 'test'
        files = ('v0_bitvars_callsite.c', 'v0_bitvars_events.c', 'v0_bitvars.c', 'transaction.c', 'source_view.c', 'full_runtime.c', 'early.c')
        subprocess.run(['cc', '-std=c11', '-pedantic', '-Wall', '-Wextra', '-Werror', '-fsanitize=address,undefined', '-ffunction-sections', '-fdata-sections', '-I', str(src), str(root / 'test_v0_bitvars_callsite.c'), *(str(src / f) for f in files), strip, '-o', str(binary)], check=True)
        subprocess.run([str(binary)], check=True)
