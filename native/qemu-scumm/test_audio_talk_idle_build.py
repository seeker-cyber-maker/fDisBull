from pathlib import Path
import subprocess
import tempfile

def test_audio_talk_idle():
    base = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory(prefix='scumm-talk-idle-') as tmp:
        binary = Path(tmp) / 'test'
        subprocess.run(['cc','-std=c11','-Wall','-Wextra','-Werror','-fsanitize=address,undefined',str(base/'test_audio_talk_idle.c'),str(base/'overlay/target/scumm/audio_talk_idle.c'),'-o',str(binary)],check=True)
        subprocess.run([str(binary)],check=True)
if __name__ == '__main__':
    test_audio_talk_idle()
