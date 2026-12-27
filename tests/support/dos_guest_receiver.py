"""Resume a selected test under a fresh interpreter with the same fDisBull imports."""
import json
import os
from pathlib import Path
import subprocess
import sys

from support.qemu_child_python import child_pythonpath


def receive(script, control):
    env = os.environ.copy()
    env['PYTHONPATH'] = child_pythonpath(inherit=True)
    # The test owns the directory and selects the script. The child reports
    # only after its Project and guest contexts are closed.
    child = subprocess.run([sys.executable, '-B', str(Path(script).resolve())], input=json.dumps(control),
                           text=True, capture_output=True, timeout=150, env=env)
    assert child.returncode == 0, child.stderr[-2000:]
    result = json.loads(child.stdout)
    assert result['pid'] != os.getpid()
    return result
