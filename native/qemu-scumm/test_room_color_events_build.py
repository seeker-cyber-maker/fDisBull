from pathlib import Path
import subprocess
import tempfile

def test_room_color_events():
    here=Path(__file__).resolve().parent
    src=here/'overlay/target/scumm'
    with tempfile.TemporaryDirectory(prefix='room-color-events-') as tmp:
        out=Path(tmp)/'test'
        subprocess.run(['cc','-std=c11','-pedantic','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-I',str(here),'-I',str(src),str(here/'test_room_color_events.c'),str(src/'room_color_events.c'),*(str(src/n) for n in ('room_color_ops.c','room_lifecycle.c','transaction.c')),'-o',str(out)],check=True)
        subprocess.run([str(out)],check=True)
