from pathlib import Path
import subprocess
import sys
import tempfile

def test_verb_events():
    here = Path(__file__).resolve().parent
    src = here / 'overlay/target/scumm'
    strip = '-Wl,-dead_strip' if sys.platform == 'darwin' else '-Wl,--gc-sections'
    with tempfile.TemporaryDirectory(prefix='verb-events-') as tmp:
        binary = Path(tmp) / 'test'
        files = ('verb_events.c', 'verb_complement.c', 'verb_logic.c', 'text_logic.c', 'source_view.c', 'early.c', 'transaction.c')
        subprocess.run(['cc', '-std=c11', '-pedantic', '-Wall', '-Wextra', '-Werror', '-Wno-misleading-indentation', '-fsanitize=address,undefined', '-ffunction-sections', '-I', str(src), str(here / 'test_verb_events.c'), *(str(src / f) for f in files), strip, '-o', str(binary)], check=True)
        subprocess.run([str(binary)], check=True)
