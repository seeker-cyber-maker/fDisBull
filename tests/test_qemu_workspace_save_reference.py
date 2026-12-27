"""Observe the shared save probe on DOSBox-X's disposable writable drive."""
import os
import shutil

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import digest
from test_qemu_dos_save_operations_native import _setup
from test_qemu_dosbox_keyboard_parity_native import _park
from test_qemu_dosbox_parity_native import _exit_code


def _status(debug, address):
    return int.from_bytes(bytes.fromhex(debug.memory(address, length=2)['hex']), 'little')


@pytest.mark.parametrize(('variant', 'kind'), [
    pytest.param('cycles', 'com', id='cycles-com'),
    pytest.param('cycles', 'mz', id='cycles-mz'),
    pytest.param('replace', 'com', id='replace-com'),
])
def test_reference_workspace_save(tmp_path, record_property, variant, kind):
    dosbox = os.environ.get('FDISBULL_DOSBOX')
    if not dosbox:
        pytest.skip('Select DOSBox-X for the workspace save reference')
    nasm = os.environ.get('NASM') or shutil.which('nasm')
    assert nasm
    directory, binary, source, marker = _setup(
        tmp_path, {'NASM': nasm}, variant=variant, kind=kind, current_drive=True)
    save = directory / 'SAVE.DAT'
    temporary = directory / 'TEMP.DAT'
    if variant == 'replace':
        save.write_bytes(b'OLD')
    else:
        assert not save.exists()
    assert not temporary.exists()
    program_hash = digest(binary)
    emulator_hash = digest(dosbox)
    with Project.create(tmp_path / 'reference.fdb', binary, image=kind) as project:
        project.analyze(max_instructions=512)
        with project.debugger(dosbox, directory, backend='dosbox') as debug:
            owner = debug.rpc.process
            assert debug.metadata['emulator_sha256'] == emulator_hash
            base = debug.static_base + (0x100 if kind == 'mz' else 0)
            if variant == 'cycles':
                # A timer wait uses HLT, so the initial disassembly stops before
                # these two authored return sites. Decode each exact marker.
                for label in ('first', 'done'):
                    project.analyze(start=hex(base + marker[label]), max_instructions=1)
                _park(debug, base + marker['first'], qemu=False)
                assert _status(debug, base + marker['status']) == 0xa11a
                assert save.read_bytes() == b'AXZ'
                first_hash = digest(save)
                expected = b'AX!'
            else:
                assert save.read_bytes() == b'OLD'
                # After the delete and immediately before DOS renames the closed file.
                _park(debug, base + marker['rename'], qemu=False)
                assert not save.exists() and temporary.read_bytes() == b'NEW'
                expected = b'NEW'
            _park(debug, base + marker['done'], qemu=False)
            status = _status(debug, base + marker['status'])
            assert status == 0xbeef
            assert save.read_bytes() == expected and not temporary.exists()
            final_hash = digest(save)
            exit_code = _exit_code(debug.run(timeout_ms=5000, fast_forward=True), qemu=False)
            assert exit_code == 42
        assert owner.poll() == 0
    assert {path.name: path.read_bytes() for path in directory.iterdir()} == {
        binary.name: source, 'ORIG.DAT': b'original', 'SAVE.DAT': expected}
    record_property('program_sha256', program_hash)
    if variant == 'cycles':
        record_property('first_save_sha256', first_hash)
    record_property('final_save_sha256', final_hash)
    record_property('guest_exit', exit_code)
    record_property('guest_status', status)
    record_property('dosbox_sha256', emulator_hash)
