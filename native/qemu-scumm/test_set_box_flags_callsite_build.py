from pathlib import Path
import subprocess
import sys
import tempfile

def test_box_flags_callsite():
    root = Path(__file__).resolve().parent
    src = root / 'overlay/target/scumm'
    strip = '-Wl,-dead_strip' if sys.platform == 'darwin' else '-Wl,--gc-sections'
    with tempfile.TemporaryDirectory(prefix='box-flags-callsite-') as tmp:
        binary = Path(tmp) / 'test'
        files = ('set_box_flags_callsite.c', 'set_box_flags_events.c', 'set_box_flags.c', 'transaction.c', 'source_view.c', 'full_runtime.c', 'early.c')
        subprocess.run(['cc', '-std=c11', '-pedantic', '-Wall', '-Wextra', '-Werror', '-Wno-misleading-indentation', '-fsanitize=address,undefined', '-ffunction-sections', '-fdata-sections', '-I', str(src), str(root / 'test_set_box_flags_callsite.c'), *(str(src / f) for f in files), strip, '-o', str(binary)], check=True)
        subprocess.run([str(binary)], check=True)
