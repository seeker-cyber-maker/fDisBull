"""Independent reference observation of the authored XMS, EMS and file record."""
from hashlib import sha256
import os
from pathlib import Path
import shutil
import struct

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import digest
from support.qemm_ledger import PAYLOAD, ledger
from test_qemu_dosbox_keyboard_parity_native import _park, _window
from test_qemu_dosbox_parity_native import _exit_code
from test_qemu_screenshot_source_native import _pixels


def reference(tmp_path, record_property):
    dosbox = os.environ.get('FDISBULL_DOSBOX')
    if not dosbox:
        pytest.skip('Select DOSBox-X to run the reference ledger')
    compiler = os.environ.get('NASM') or shutil.which('nasm')
    assert compiler
    code, offsets = ledger(tmp_path, compiler)
    game = tmp_path / 'private'
    game.mkdir()
    source = game / 'LEDGER.COM'
    source.write_bytes(code)
    record_property('ledger_dosbox_sha256', digest(Path(dosbox)))
    record_property('ledger_client_sha256', digest(source))
    db = tmp_path / 'reference.fdb'
    with Project.create(db, source, image='com') as project:
        project.analyze(max_instructions=1024)
    with Project(db) as project, project.debugger(dosbox, game, backend='dosbox') as debug:
        owner = debug.rpc.process
        addr = {label: debug.static_base + offset - 0x100 for label, offset in offsets.items()}

        def state(stage):
            raw = bytes.fromhex(debug.memory(addr['report'], length=56)['hex'])
            flag, xms, ems, window, handle, cursor, shift, key, count, eof, physical, disk, memory = (
                struct.unpack('<10HI16s16s', raw))
            assert flag == stage and xms and ems and window and handle >= 5 and cursor == 5 and shift & 2
            assert physical >= 0x100000
            assert debug.memory(addr['payload'], length=16)['hex'] == '00' * 16
            if stage == 1:
                assert key == count == 0 and eof == 0xffff
                assert disk == PAYLOAD[:5] + bytes(11) and memory == bytes(16)
            else:
                assert key == 0x1e41 and count == 11 and eof == 0
                assert disk == memory == PAYLOAD
            return raw

        _park(debug, addr['wait_shift'], qemu=False)
        shift = debug.keyboard.key_down('shift')['lease']
        _window(debug, 70, qemu=False)
        red = debug.screenshot('red.png', hooks=False)
        before = _pixels(project, red['artifact'], (255, 0, 0))
        _park(debug, addr['ready'], qemu=False)
        state(1)
        key = debug.keyboard.key_down('a')['lease']
        _park(debug, addr['read_end'], qemu=False)
        assert debug.memory(addr['report'] + 24, length=32)['hex'] == (PAYLOAD + bytes(16)).hex()
        _park(debug, addr['painted'], qemu=False)
        joined = state(2)
        _window(debug, 70, qemu=False)
        green = debug.screenshot('green.png', hooks=False)
        after = _pixels(project, green['artifact'], (0, 255, 0))
        _park(debug, addr['painted'], qemu=False)
        assert state(2) == joined
        debug.keyboard.key_up(key)
        # DOSBox-X admits only one queued release at a time.
        _window(debug, 10, qemu=False)
        debug.keyboard.key_up(shift)
        _park(debug, addr['closed'], qemu=False)
        assert state(2) == joined
        _park(debug, addr['confirmed'], qemu=False)
        readback = bytes.fromhex(debug.memory(addr['payload'], length=16)['hex'])
        assert readback == PAYLOAD
        done = debug.run(timeout_ms=15000, fast_forward=True)
        status = _exit_code(done, qemu=False)
        assert status == 42
    assert owner.poll() == 0 and source.read_bytes() == code
    result = dict(source=digest(source), cursor=int.from_bytes(joined[10:12], 'little'),
                  readback=sha256(readback).hexdigest(), key=joined[14:16].hex(), payload=sha256(joined[-16:]).hexdigest(),
                  waiting=before, joined=after, exit_code=status)
    for name, value in result.items():
        record_property('reference_ledger_' + name, value)
    return result


def test_ledger_rejoins_on_reference(tmp_path, record_property):
    reference(tmp_path, record_property)
