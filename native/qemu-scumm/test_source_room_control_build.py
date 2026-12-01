import os
from pathlib import Path
import subprocess
import tempfile


def test_source_room_control_sanitized():
    base=Path(__file__).resolve().parent;src=base/'overlay/target/scumm'
    with tempfile.TemporaryDirectory(prefix='scumm-room-graph-') as tmp:
        binary=Path(tmp)/'test'
        subprocess.run([os.environ.get('CC','cc'),'-std=c11','-Wall','-Wextra','-Werror','-pedantic','-fsanitize=address,undefined','-I',str(base),'-I',str(src),str(base/'test_source_room_control.c'),str(src/'early.c'),'-o',str(binary)],check=True)
        subprocess.run([str(binary)],check=True)
