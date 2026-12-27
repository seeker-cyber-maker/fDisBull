"""The offline DOS broker must work with only its packaged Python files."""
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys

from fdisbull.dos_runtime import resources


def test_guest_can_prepare_default_launch_without_host_imports(tmp_path, monkeypatch):
    members = resources()
    for name, source in members.items():
        destination = tmp_path / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
    # Exercise the same lazy imports as dos.start before any emulator spawn.
    probe = """
from pathlib import Path
import json, subprocess, sys
sys.path.insert(0, str(Path('opt/fdisbull').resolve()))
import dos_broker

class ReachedLaunch(Exception):
    pass

def stop_before_launch(*args, **kwargs):
    raise ReachedLaunch()

subprocess.Popen = stop_before_launch
try:
    dos_broker.DOSBoxRPC(sys.executable, Path.cwd())
except ReachedLaunch:
    print(json.dumps(sorted(dos_broker.RESOURCES)))
else:
    raise AssertionError('DOS guest did not reach the launch boundary')
"""
    result = subprocess.run([sys.executable, '-I', '-S', '-B', '-c', probe], cwd=tmp_path,
                            capture_output=True, timeout=15, text=True)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == sorted(members)
    root = Path(__file__).resolve().parents[1]
    monkeypatch.syspath_prepend(str(root / 'scripts' / 'ci'))
    plan = runpy.run_path(str(root / 'scripts' / 'ci' / 'unified-runtime-inputs.py'))
    declared = plan['RESOURCES']['dos']
    assert sorted(declared) == sorted(members)
    for name, path in declared.items():
        assert (root / path).read_bytes() == members[name].read_bytes()
