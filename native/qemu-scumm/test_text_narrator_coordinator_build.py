from pathlib import Path
import subprocess
import tempfile

def test_narrator_coordinator():
    base = Path(__file__).resolve().parent
    source = base/'overlay/target/scumm'
    with tempfile.TemporaryDirectory(prefix='scumm-narrator-coordinator-') as tmp:
        binary = Path(tmp)/'test'
        subprocess.run(['cc','-std=c11','-Wall','-Wextra','-Werror','-fsanitize=address,undefined',str(base/'test_text_narrator_coordinator.c'),*(str(source/f) for f in ('text_narrator_coordinator.c','text_ui_headless.c','audio_talk_idle.c')),'-o',str(binary)],check=True)
        subprocess.run([str(binary)],check=True)
if __name__ == '__main__':
    test_narrator_coordinator()
