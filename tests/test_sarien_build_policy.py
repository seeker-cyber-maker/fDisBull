"""Build-policy tests with an isolated compiler stand-in."""
import importlib.util
import json
from pathlib import Path
import types

import pytest

MODULE_PATH = Path(__file__).resolve().parents[1] / 'native/qemu-agi/build_sarien_scene.py'


@pytest.fixture
def scene_builder():
    spec = importlib.util.spec_from_file_location('build_sarien_scene', MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _prepare_source(module, tmp_path, monkeypatch):
    source = tmp_path / 'src'
    source.mkdir()
    for name in ('sarien_scene.c', 'sarien_scene.h', 'COPYING.sarien.txt'):
        (source / name).write_bytes(b'input ' + name.encode())
    monkeypatch.setattr(module, '__file__', str(source / 'build_sarien_scene.py'))
    monkeypatch.setattr(module, 'sys', types.SimpleNamespace(platform='linux'))
    monkeypatch.setattr(module.shutil, 'disk_usage', lambda path: types.SimpleNamespace(free=0))
    compiler = tmp_path / 'cc'
    compiler.write_text('fake compiler')
    compiler.chmod(0o755)
    monkeypatch.setattr(module.shutil, 'which', lambda name: str(compiler))
    monkeypatch.setattr(module.subprocess, 'check_output', lambda *args, **kwargs: 'fake cc 1.0')
    return tmp_path / 'out'


def test_low_reported_free_space_does_not_block_build(tmp_path, monkeypatch, scene_builder):
    output = _prepare_source(scene_builder, tmp_path, monkeypatch)

    class FakeProcess:
        pid = 4321

        def __init__(self, command, **kwargs):
            self.command = command

        def wait(self, timeout=None):
            Path(self.command[self.command.index('-o') + 1]).write_bytes(b'fake library')
            return 0

    monkeypatch.setattr(scene_builder.subprocess, 'Popen', FakeProcess)
    receipt = scene_builder.build(output)

    assert receipt['status'] == 'built'
    assert receipt['exit_code'] == 0
    assert (output / 'libagi-scene.so').read_bytes() == b'fake library'


def test_non_linux_is_still_refused(tmp_path, monkeypatch, scene_builder):
    monkeypatch.setattr(scene_builder, 'sys', types.SimpleNamespace(platform='darwin'))
    with pytest.raises(RuntimeError, match='Linux only'):
        scene_builder.build(tmp_path / 'out')


def test_injected_io_failure_still_surfaces(tmp_path, monkeypatch, scene_builder):
    output = _prepare_source(scene_builder, tmp_path, monkeypatch)

    def failing_popen(*args, **kwargs):
        raise OSError(28, 'No space left on device')

    monkeypatch.setattr(scene_builder.subprocess, 'Popen', failing_popen)
    with pytest.raises(OSError, match='No space left on device'):
        scene_builder.build(output)
    receipt = json.loads((output / 'receipt.json').read_text())
    assert receipt['status'] == 'failed'
    assert receipt['error']['type'] == 'OSError'
