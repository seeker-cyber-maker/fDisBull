#!/usr/bin/env python3
"""Build and run the portable canonical-decoder text PRINT fixture."""
from pathlib import Path
import subprocess
import sys
import tempfile

def test_text_print_portable():
    base=Path(__file__).resolve().parent;source=base/'overlay/target/scumm'
    with tempfile.TemporaryDirectory(prefix='scumm-text-print-') as tmp:
        binary=Path(tmp)/'text-print-test'
        dead_strip='-Wl,-dead_strip' if sys.platform=='darwin' else '-Wl,--gc-sections'
        subprocess.run(['cc','-std=c11','-Wall','-Wextra','-Werror','-fsanitize=address,undefined',
                        '-ffunction-sections','-I',str(source),str(base/'test_text_print.c'),
                        str(source/'text_print.c'),str(source/'text_convert.c'),str(source/'text_logic.c'),str(source/'early.c'),
                        dead_strip,'-o',str(binary)],check=True)
        subprocess.run([str(binary)],check=True)
if __name__=='__main__':test_text_print_portable()
