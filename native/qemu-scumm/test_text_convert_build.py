#!/usr/bin/env python3
"""Build and run the portable source-token conversion fixture."""
from pathlib import Path
import subprocess
import tempfile

def test_text_convert_portable():
    base=Path(__file__).resolve().parent;source=base/'overlay/target/scumm'
    with tempfile.TemporaryDirectory(prefix='scumm-text-convert-') as tmp:
        binary=Path(tmp)/'text-convert-test'
        subprocess.run(['cc','-std=c11','-Wall','-Wextra','-Werror','-fsanitize=address,undefined',
                        '-I',str(source),str(base/'test_text_convert.c'),str(source/'text_convert.c'),
                        str(source/'text_logic.c'),'-o',str(binary)],check=True)
        subprocess.run([str(binary)],check=True)
if __name__=='__main__':test_text_convert_portable()
