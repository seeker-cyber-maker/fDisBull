from pathlib import Path
import subprocess
import sys
import tempfile

def test_verb_complement_callsite():
    root = Path(__file__).resolve().parent
    src = root / 'overlay/target/scumm'
    strip = '-Wl,-dead_strip' if sys.platform == 'darwin' else '-Wl,--gc-sections'
    with tempfile.TemporaryDirectory(prefix='verb-callsite-') as tmp:
        binary = Path(tmp) / 'test'
        files = ('verb_complement_callsite.c', 'verb_events.c', 'verb_complement.c', 'verb_logic.c', 'text_logic.c', 'transaction.c', 'source_view.c', 'full_runtime.c', 'early.c')
        subprocess.run(['cc', '-std=c11', '-pedantic', '-Wall', '-Wextra', '-Werror', '-Wno-misleading-indentation', '-fsanitize=address,undefined', '-ffunction-sections', '-fdata-sections', '-I', str(src), str(root / 'test_verb_complement_callsite.c'), *(str(src / f) for f in files), strip, '-o', str(binary)], check=True)
        subprocess.run([str(binary)], check=True)
