"""Exercise stopTalk planning and its canonical LOADROOM callsite."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def test_room_stop_talk_c11_sanitized():
    base = Path(__file__).resolve().parent
    src = base / 'overlay/target/scumm'
    strip = '-Wl,-dead_strip' if sys.platform == 'darwin' else '-Wl,--gc-sections'
    cc = os.environ.get('CC', 'cc')
    with tempfile.TemporaryDirectory(prefix='scumm-room-stop-') as tmp:
        for name, sources in (
            ('test_room_stop_talk.c', ('room_stop_talk.c', 'audio_talk_idle.c', 'text_ui_headless.c', 'dialog_context.c')),
            ('test_room_stop_talk_callsite.c', ('room_stop_talk_callsite.c', 'room_same_load_callsite.c', 'room_lifecycle.c', 'source_view.c', 'full_runtime.c', 'early.c')),
        ):
            binary = Path(tmp) / name.removesuffix('.c')
            subprocess.run([cc, '-std=c11', '-Wall', '-Wextra', '-Werror', '-pedantic',
                            '-fsanitize=address,undefined', '-ffunction-sections', '-fdata-sections',
                            '-I', str(base), '-I', str(src), str(base / name),
                            *(str(src / source) for source in sources), strip, '-o', str(binary)], check=True)
            subprocess.run([str(binary)], check=True)
