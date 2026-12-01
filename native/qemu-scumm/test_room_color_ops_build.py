from pathlib import Path
import subprocess
import tempfile

def test_room_color_ops():
    base=Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory(prefix='room-color-') as tmp:
        binary=Path(tmp)/'test'
        subprocess.run(['cc','-std=c11','-pedantic','-Wall','-Wextra','-Werror','-fsanitize=address,undefined',str(base/'test_room_color_ops.c'),str(base/'overlay/target/scumm/room_color_ops.c'),str(base/'overlay/target/scumm/room_lifecycle.c'),'-o',str(binary)],check=True)
        subprocess.run([str(binary)],check=True)
