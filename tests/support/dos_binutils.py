"""Resolve the GNU x86 toolchain for the authored DOS assembly fixtures."""
import os
import shutil

import pytest


def x86_binutils():
    """Honor explicit tools before looking for a complete i686 ELF pair."""
    choices = ('as', 'ld')
    selected = [os.environ.get('FDISBULL_' + name.upper()) for name in choices]
    if not any(selected):
        pair = [shutil.which('i686-elf-' + name) for name in choices]
        if all(pair):
            return tuple(pair)
    result = []
    for name, override in zip(choices, selected):
        path = shutil.which(override or name)
        if path is None:
            pytest.fail(f'Set FDISBULL_{name.upper()} to an executable GNU x86 {name}')
        result.append(path)
    return tuple(result)
