"""Test source-bound object position routing under sanitizers."""
from pathlib import Path
import subprocess
import tempfile

def test_object_position_query():
    root = Path(__file__).resolve().parent
    src = root / 'overlay/target/scumm'
    with tempfile.TemporaryDirectory(prefix='scumm-object-position-') as tmp:
        binary = Path(tmp) / 'test'
        subprocess.run(['cc','-std=c11','-Wall','-Wextra','-Werror','-pedantic','-fsanitize=address,undefined','-I',str(src),str(root/'test_object_position_query.c'),str(src/'object_position_query.c'),str(src/'object_inventory_logic.c'),'-o',str(binary)],check=True)
        subprocess.run([str(binary)],check=True)
