from pathlib import Path
import subprocess
import sys
import tempfile

def test_text_prepare():
    base = Path(__file__).resolve().parent
    source = base/'overlay/target/scumm'
    with tempfile.TemporaryDirectory(prefix='scumm-text-prepare-') as tmp:
        binary = Path(tmp)/'test'
        dead_strip='-Wl,-dead_strip' if sys.platform=='darwin' else '-Wl,--gc-sections'
        subprocess.run(['cc','-std=c11','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-ffunction-sections',str(base/'test_text_prepare.c'),*(str(source/f) for f in ('text_prepare.c','text_convert.c','text_logic.c','text_print.c','early.c')),dead_strip,'-o',str(binary)],check=True)
        subprocess.run([str(binary)],check=True)
if __name__ == '__main__':
    test_text_prepare()
