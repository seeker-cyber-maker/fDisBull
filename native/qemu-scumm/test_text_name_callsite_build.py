"""Validate same-dispatch actor-name expansion against immutable source views."""
from pathlib import Path
import subprocess
import sys
import tempfile

def test_text_name_callsite_sanitized():
    root=Path(__file__).resolve().parent;src=root/'overlay/target/scumm'
    strip='-Wl,-dead_strip' if sys.platform=='darwin' else '-Wl,--gc-sections'
    with tempfile.TemporaryDirectory(prefix='scumm-text-name-') as tmp:
        binary=Path(tmp)/'test'
        files=('verb_authority.c','text_name_callsite.c','text_expand.c','text_callsite.c','text_print.c','text_convert.c','text_logic.c','actor_name.c','source_view.c','full_runtime.c','early.c')
        subprocess.run(['cc','-std=c11','-Wall','-Wextra','-Werror','-pedantic','-fsanitize=address,undefined','-ffunction-sections','-fdata-sections','-I',str(root),'-I',str(src),str(root/'test_text_name_callsite.c'),*[str(src/n) for n in files],strip,'-o',str(binary)],check=True)
        subprocess.run([str(binary)],check=True)
