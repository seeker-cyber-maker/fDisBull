"""Carry the parent interpreter's two product imports into a fresh controller."""
import os
from pathlib import Path

import fdisbull
import fdisbull_core


def package_files():
    return {package.__name__: str(Path(package.__file__).resolve())
            for package in (fdisbull, fdisbull_core)}


def child_pythonpath(*extra, inherit=False):
    """Source roots are separate. Installed wheels commonly share one root."""
    roots = [str(Path(file).parents[1]) for file in package_files().values()]
    roots.extend(os.fspath(path) for path in extra if path)
    if inherit:
        roots.extend(path for path in os.environ.get('PYTHONPATH', '').split(os.pathsep) if path)
    return os.pathsep.join(dict.fromkeys(roots))
