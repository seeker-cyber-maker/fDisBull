"""Independent DOSBox-X reference using disposable folders for each file trial."""
import os
from pathlib import Path
import shutil

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import digest
from support.dos_workspace_slots import LEFT, RIGHT, slots
from test_qemu_dos_workspace_native import _mz
from test_qemu_dosbox_keyboard_parity_native import _park
from test_qemu_dosbox_parity_native import _exit_code


@pytest.mark.parametrize('image', ['com', 'mz'])
@pytest.mark.parametrize('candidate', [False, True], ids=['baseline', 'layer'])
def test_reference_independent_file_positions(tmp_path, image, candidate, record_property):
    dosbox = os.environ.get('FDISBULL_DOSBOX')
    if not dosbox:
        pytest.skip('Select DOSBox-X for the workspace reference')
    nasm = os.environ.get('NASM') or shutil.which('nasm')
    assert nasm
    code, offsets = slots(tmp_path, nasm)
    directory = tmp_path / 'disposable'
    directory.mkdir()
    source = directory / ('SLOTS.COM' if image == 'com' else 'SLOTS.EXE')
    source.write_bytes(code if image == 'com' else _mz(code))
    before = digest(source)
    left = directory / 'LEFT' / 'SLOT.DAT'
    right = directory / 'RIGHT' / 'SLOT.DAT'
    for path, data in ((left, LEFT), (right, RIGHT)):
        path.parent.mkdir()
        path.write_bytes(data)
    expected_left = b'L>bdef' if candidate else b'L>adef'
    expected_right = b'RB!' if candidate else b'RA!'
    with Project.create(tmp_path / 'ref.fdb', source, image=image) as project:
        project.analyze(max_instructions=512)
        with project.debugger(dosbox, directory, backend='dosbox') as debug:
            owner = debug.rpc.process
            base = debug.static_base + (0 if image == 'com' else 0x100)
            _park(debug, base + offsets['ready'], qemu=False)
            assert debug.memory(base + offsets['status'], length=2)['hex'] == '0100'
            if candidate:
                debug.layer_patch('second-slot', base + offsets['selection'] + 1,
                                  expected_hex='61', data_hex='62', kind='execute')
            _park(debug, base + offsets['done'], qemu=False)
            assert debug.memory(base + offsets['status'], length=2)['hex'] == '0200'
            observed = debug.memory(base + offsets['observed'], length=12)['hex']
            assert bytes.fromhex(observed) == b'd3' + expected_left + expected_right + b'3'
            assert _exit_code(debug.run(timeout_ms=5000, fast_forward=True), qemu=False) == 42
        assert owner.poll() == 0
    assert digest(source) == before
    assert left.read_bytes() == expected_left
    assert right.read_bytes() == RIGHT[:510] + expected_right + RIGHT[513:]
    record_property('dosbox_sha256', digest(Path(dosbox)))
    record_property('program_sha256', before)
    record_property('guest_readback', observed)
    record_property('left_sha256', digest(left))
    record_property('right_sha256', digest(right))
