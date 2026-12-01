from pathlib import Path
import subprocess
import sys
import tempfile

def test_actor_elevation_context():
    base=Path(__file__).resolve().parent;src=base/'overlay/target/scumm'
    with tempfile.TemporaryDirectory(prefix='scumm-elevation-context-') as tmp:
        binary=Path(tmp)/'test';strip='-Wl,-dead_strip' if sys.platform=='darwin' else '-Wl,--gc-sections'
        subprocess.run(['cc','-std=c11','-pedantic','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-ffunction-sections',str(base/'test_actor_elevation_context.c'),*(str(src/f) for f in ('actor_elevation_context.c','actor_query.c','early.c')),strip,'-o',str(binary)],check=True)
        subprocess.run([str(binary)],check=True)
