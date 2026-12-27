"""The installed QEMU DOS stack must work without importing the DOSBox transport."""
import ast
import json
from pathlib import Path
import subprocess
import sys

import fdisbull


def test_qemu_stack_imports_without_loading_dosbox_transport(tmp_path):
    probe = """
import json, sys
from pathlib import Path
sys.path[:] = json.loads(sys.argv[1])

class NoLegacyTransport:
    def find_spec(self, fullname, *args):
        if fullname == 'fdisbull.dosbox_rpc':
            raise AssertionError('DOSBox transport imported by a QEMU client')

sys.meta_path.insert(0, NoLegacyTransport())
from fdisbull import cli, project, qemu_dos_process, qemu_guest_doctor, qemu_doctor
from fdisbull import qemu_fetch_trace, qemu_input, qemu_step_over, z_controller, z_qemu
from fdisbull.debugger import DebuggerError
from fdisbull.qemu_control import QMPCommandError
cli.parser()
from fdisbull import dos_tools
assert dos_tools.parser().parse_args(['debug', 'a', '--backend', 'qemu-dos',
                                     '--game-dir', 'g', '--executable', 'q']).backend == 'qemu-dos'
calls = []
cli.serve = lambda project, debug_launch: calls.append((project, debug_launch)) or 0
assert dos_tools.main(['debug', 'a', '--backend', 'qemu-dos', '--game-dir', 'g', '--executable', 'q']) == 0
assert calls[0][1]['backend'] == 'qemu-dos'
assert issubclass(QMPCommandError, DebuggerError)
assert 'fdisbull.dosbox_rpc' not in sys.modules
print(Path(project.__file__).resolve().parent)
"""
    paths = [str(Path(entry).resolve()) for entry in sys.path if entry]
    child = subprocess.run([sys.executable, '-I', '-B', '-c', probe, json.dumps(paths)],
                           cwd=tmp_path, capture_output=True, text=True, timeout=30)
    assert child.returncode == 0, child.stderr
    assert Path(child.stdout.strip()) == Path(fdisbull.__file__).resolve().parent


def test_native_qemu_modules_do_not_depend_on_the_dosbox_transport():
    root = Path(fdisbull.__file__).resolve().parent
    modules = sorted(root.glob('qemu*.py'))
    assert root / 'qemu_dos_process.py' in modules
    violations = []
    for path in modules:
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if isinstance(node, ast.ImportFrom):
                names = ([node.module] if node.module else []) + [item.name for item in node.names]
            elif isinstance(node, ast.Import):
                names = [item.name for item in node.names]
            else:
                continue
            if any(name.split('.')[-1] == 'dosbox_rpc' for name in names):
                violations.append(f'{path.name}:{node.lineno}')
    assert not violations, violations


def test_shared_errors_are_identical_across_backends_and_copy_shutdown_details():
    from fdisbull import debugger, dosbox_rpc
    from fdisbull.debug_errors import DebuggerError, DebuggerShutdownError

    assert debugger.DebuggerError is dosbox_rpc.DebuggerError is DebuggerError
    assert debugger.DebuggerShutdownError is dosbox_rpc.DebuggerShutdownError is DebuggerShutdownError
    assert debugger.DOSBoxRPC is dosbox_rpc.DOSBoxRPC
    assert dosbox_rpc.DOSBoxRPC.rpc_error_type is DebuggerError
    receipt = dict(reason='guest stayed active', cleanup={'reaped': False})
    error = DebuggerShutdownError(receipt)
    assert isinstance(error, DebuggerError) and 'guest stayed active' in str(error)
    receipt['cleanup']['reaped'] = True
    assert error.receipt['cleanup'] == {'reaped': False}
