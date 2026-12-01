from pathlib import Path
import subprocess
import sys
import tempfile

def test_v0_bitvars():
 here=Path(__file__).resolve().parent;src=here/'overlay/target/scumm'
 with tempfile.TemporaryDirectory(prefix='v0-bitvars-') as tmp:
  binary=Path(tmp)/'test';strip='-Wl,-dead_strip' if sys.platform=='darwin' else '-Wl,--gc-sections'
  subprocess.run(['cc','-std=c11','-pedantic','-Wall','-Wextra','-Werror','-Wno-misleading-indentation','-fsanitize=address,undefined','-ffunction-sections','-I',str(src),'-I',str(here),str(here/'test_v0_bitvars.c'),str(src/'v0_bitvars.c'),str(src/'early.c'),strip,'-o',str(binary)],check=True)
  subprocess.run([str(binary)],check=True)
