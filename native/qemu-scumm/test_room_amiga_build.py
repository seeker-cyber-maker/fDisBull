from hashlib import sha256
import os
from pathlib import Path
import subprocess
import tempfile


def test_room_amiga_sanitized():
    base = Path(__file__).resolve().parent
    src = base / 'overlay/target/scumm'
    with tempfile.TemporaryDirectory(prefix='scumm-room-amiga-') as tmp:
        binary = Path(tmp) / 'test'
        subprocess.run([os.environ.get('CC', 'cc'), '-std=c11', '-Wall', '-Wextra', '-Werror', '-pedantic', '-fsanitize=address,undefined', '-I', str(base), '-I', str(src), str(base / 'test_room_amiga.c'), str(src / 'room_lifecycle.c'), '-o', str(binary)], check=True)
        result = subprocess.check_output([str(binary)])
        assert len(result) == 957
        assert sha256(result).hexdigest() == "f44c0af3b6829b90115cce7bce4395f21948c329dc43d7c27a664810343ee3c8"
