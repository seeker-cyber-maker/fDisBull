#!/usr/bin/env python3
"""Build and run the authored owner getter test against the canonical decoder."""
from pathlib import Path
import argparse
import os
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--source-root', required=True, type=Path,
                        help='fDisBull source checkout root, containing native/qemu-scumm')
    args = parser.parse_args()
    base = args.source_root.resolve() / 'native/qemu-scumm'
    src = base / 'overlay/target/scumm'
    for required in ('early.c', 'full_runtime.c', 'early.h', 'full_runtime.h', 'object_logic.h'):
        if not (src / required).exists() and not (base / required).exists():
            parser.error(f'missing source input: {required} under {base}')
    compiler = os.environ.get('CC', 'cc')
    strip = '-Wl,-dead_strip' if sys.platform == 'darwin' else '-Wl,--gc-sections'
    with tempfile.TemporaryDirectory(prefix='scumm-owner-query-') as tmp:
        binary = Path(tmp) / 'test-owner-query'
        subprocess.run([
            compiler, '-std=c11', '-Wall', '-Wextra', '-Werror', '-pedantic',
            '-fsanitize=address,undefined', '-ffunction-sections', '-fdata-sections',
            '-I', str(base), '-I', str(src), '-I', str(HERE),
            str(HERE / 'test_object_owner_query.c'), str(src / 'object_owner_query.c'),
            str(src / 'full_runtime.c'), str(src / 'early.c'), strip, '-o', str(binary)
        ], check=True)
        subprocess.run([str(binary)], check=True)

if __name__ == '__main__':
    main()
