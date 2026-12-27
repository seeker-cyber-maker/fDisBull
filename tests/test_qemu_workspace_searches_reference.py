"""DOSBox-X reference for the same authored COM/MZ and two input directories."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import struct

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import digest
from test_qemu_dosbox_keyboard_parity_native import _park
from test_qemu_dosbox_parity_native import _exit_code
from test_qemu_workspace_searches_native import _inputs_tree, _program, _tree


@pytest.mark.parametrize('image', ['com', 'mz'])
def test_reference_two_directory_searches_and_relative_reopen(tmp_path, image, record_property):
    dosbox = os.environ.get('FDISBULL_DOSBOX')
    if not dosbox:
        pytest.skip('Select DOSBox-X for the workspace reference')
    emulator = Path(dosbox).expanduser().resolve(strict=True)
    nasm = os.environ.get('NASM') or shutil.which('nasm')
    assert nasm
    com, offsets = _program(tmp_path, nasm)
    directory = tmp_path / 'disposable'
    program = _inputs_tree(directory, image, com)
    original = _tree(directory)
    with Project.create(tmp_path / 'reference.fdb', program, image=image) as project:
        # The MZ wrapper places the same ORG 100h code after 256 bytes of padding.
        bias = 0x100 if image == 'mz' else 0
        base = project.regions(1)[0].start + bias
        for label in ('ready', 'second', 'done'):
            project.analyze(start=hex(base + offsets[label]), max_instructions=1)
        with project.debugger(str(emulator), directory, backend='dosbox') as debug:
            owner = debug.rpc.process
            assert debug.metadata['source_sha256'] == original[program.name]
            assert debug.metadata['emulator_sha256'] == digest(emulator)

            def read(label, length, *, skip=0):
                data = bytes.fromhex(debug.memory(base + offsets[label] + skip, length=length)['hex'])
                assert len(data) == length
                return data

            def names():
                # DOS publishes the result name at offset 30. Ignore all
                # driver-specific search bookkeeping and enumeration order.
                return [read(label, 13, skip=30).split(b'\0', 1)[0]
                        for label in ('left_dta', 'right_dta')]

            _park(debug, base + offsets['ready'], qemu=False)
            assert read('observed', 4) == b'L\0\0\0'
            first = names()
            _park(debug, base + offsets['second'], qemu=False)
            offset, segment = struct.unpack('<HH', read('active', 4))
            active_right = segment * 16 + offset == debug.runtime_base + bias + offsets['right_dta']
            assert active_right
            for current, following, expected in zip(first, names(),
                    ({b'L1.IDX', b'L2.IDX'}, {b'R1.IDX', b'R2.IDX'}), strict=True):
                assert {current, following} == expected

            _park(debug, base + offsets['done'], qemu=False)
            errors = struct.unpack('<HH', read('errors', 4))
            assert errors == (0x12, 0x12)
            # AH=47h returns the directory relative to the default drive.
            # This fixture uses C: on DOSBox-X and D: on FreeDOS.
            right_cwd = read('cwd', 64).split(b'\0', 1)[0] == b'RIGHT'
            assert right_cwd
            observed = read('observed', 4)
            assert observed == b'LARB'
            code = _exit_code(debug.run(timeout_ms=5000, fast_forward=True), qemu=False)
            assert code == 42
        assert owner.poll() == 0
    assert _tree(directory) == original
    record_property('dosbox_sha256', digest(emulator))
    record_property('program_sha256', original[program.name])
    record_property('inputs_sha256', sha256(json.dumps(original, sort_keys=True, separators=(',', ':')).encode()).hexdigest())
    record_property('guest_readback_sha256', sha256(observed).hexdigest())
    record_property('active_right_dta', int(active_right))
    record_property('right_cwd', int(right_cwd))
    record_property('exhausted_searches', errors.count(0x12))
    record_property('guest_exit', code)
