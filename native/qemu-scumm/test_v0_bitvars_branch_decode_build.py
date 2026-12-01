from pathlib import Path
import subprocess
import tempfile

def test_branch_fixture_uses_canonical_cpu_decoder():
    root=Path(__file__).resolve().parent
    here=Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory(prefix='v0-bitvars-branch-decode-') as td:
        binary=Path(td)/'decode'
        subprocess.run(['cc','-std=c11','-pedantic','-Wall','-Wextra','-Werror',
            '-I',str(root/'overlay/target/scumm'),str(here/'test_v0_bitvars_branch_decode.c'),
            str(root/'overlay/target/scumm/early.c'),'-o',str(binary)],check=True)
        subprocess.run([str(binary)],check=True)
