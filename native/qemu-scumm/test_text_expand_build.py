from pathlib import Path
import subprocess
import sys
import tempfile

def test_text_expand():
    base=Path(__file__).resolve().parent;source=base/'overlay/target/scumm'
    with tempfile.TemporaryDirectory(prefix='scumm-text-expand-') as tmp:
        binary=Path(tmp)/'test';strip='-Wl,-dead_strip' if sys.platform=='darwin' else '-Wl,--gc-sections'
        subprocess.run(['cc','-std=c11','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-ffunction-sections',str(base/'test_text_expand.c'),*(str(source/f) for f in ('text_expand.c','text_logic.c','early.c')),strip,'-o',str(binary)],check=True)
        subprocess.run([str(binary)],check=True)
if __name__=='__main__':test_text_expand()
