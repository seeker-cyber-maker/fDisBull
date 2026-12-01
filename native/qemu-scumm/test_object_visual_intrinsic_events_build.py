from pathlib import Path
import subprocess
import tempfile

def test_intrinsic_events():
    here=Path(__file__).resolve().parent
    src=here/'overlay/target/scumm'
    with tempfile.TemporaryDirectory(prefix='intrinsic-events-') as tmp:
        binary=Path(tmp)/'test'
        subprocess.run(['cc','-std=c11','-pedantic','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-I',str(here),'-I',str(src),str(here/'test_object_visual_intrinsic_events.c'),str(src/'object_visual_intrinsic_events.c'),str(src/'transaction.c'),'-o',str(binary)],check=True)
        subprocess.run([str(binary)],check=True)
