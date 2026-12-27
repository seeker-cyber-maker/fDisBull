"""Test source and wheel import selection without starting a guest."""
import json
import os
import subprocess
import sys

import pytest

from support.qemu_child_python import child_pythonpath, package_files


def test_fresh_controller_imports_the_parent_product_and_core(tmp_path):
    # -S disables site discovery. Only the two explicit product roots remain.
    script = """
import json
from pathlib import Path
import fdisbull, fdisbull_core
from fdisbull import memory_search
from fdisbull_core import memory_search as shared
assert memory_search.start_search is shared.start_search
print(json.dumps({p.__name__: str(Path(p.__file__).resolve()) for p in (fdisbull, fdisbull_core)}))
"""
    child = subprocess.run([sys.executable, '-B', '-P', '-S', '-c', script],
                           cwd=tmp_path, env=dict(os.environ, PYTHONPATH=child_pythonpath()),
                           capture_output=True, text=True, timeout=30)
    assert child.returncode == 0, child.stderr
    assert json.loads(child.stdout) == package_files()


@pytest.mark.parametrize('shared_root', [False, True])
def test_only_imported_roots_precede_extra_paths(tmp_path, monkeypatch, shared_root):
    import fdisbull
    import fdisbull_core

    app = tmp_path / 'app'
    core = app if shared_root else tmp_path / 'shared'
    for root, module in ((app, fdisbull), (core, fdisbull_core)):
        monkeypatch.setattr(module, '__file__', str(root / module.__name__ / '__init__.py'))
    expected = [app] if shared_root else [app, core]
    extras = tmp_path / 'tests'
    monkeypatch.setenv('PYTHONPATH', os.pathsep.join(map(str, [core, extras, ''])))
    assert child_pythonpath() == os.pathsep.join(map(str, expected))
    assert child_pythonpath(inherit=True) == os.pathsep.join(map(str, [*expected, extras]))
    assert child_pythonpath(extras, '', core, extras) == os.pathsep.join(map(str, [*expected, extras]))


def test_restart_rejects_different_core_before_runtime_discovery(tmp_path, monkeypatch):
    import test_qemu_checkpoint_host_restart_native as restart

    monkeypatch.setattr(restart, '_inputs', lambda: pytest.fail('runtime discovery started'))
    origins = dict(package_files(), fdisbull_core=str(tmp_path / 'different' / '__init__.py'))
    control = tmp_path / 'control.json'
    control.write_text(json.dumps(dict(python_packages=origins)))
    with pytest.raises(AssertionError):
        restart._child(control)


def test_receiver_keeps_parent_imports_with_a_different_shell_path(tmp_path, monkeypatch):
    from support.dos_guest_receiver import receive

    script = tmp_path / 'imports.py'
    script.write_text("""
import json
import os
from pathlib import Path
import sys
import fdisbull, fdisbull_core

actual = {p.__name__: str(Path(p.__file__).resolve()) for p in (fdisbull, fdisbull_core)}
assert actual == json.load(sys.stdin)
print(json.dumps(dict(pid=os.getpid(), imports=actual)))
""")
    monkeypatch.setenv('PYTHONPATH', str(tmp_path / 'unrelated'))
    assert receive(script, package_files())['imports'] == package_files()
