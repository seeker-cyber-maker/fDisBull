"""Strict direct DOSBox-X cuts. The prepared, QEMU and paired checks remain separate."""
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import struct
from zipfile import ZipFile

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import digest
from test_dos_fallback_rehearsal_native import _idle_keyboard
from test_dos_workload_fallback_native import _finish_game, _play_to_save, _rendered, _state
from test_qemu_dos_workloads_native import DICE, DICE_SHA, SNAKE, SNAKE_SHA, _advance, _physical, _tree


def _enter_console_idle(debug):
    caller = debug.registers()
    psp = int(caller['segments']['cs'], 16)
    assert int(caller['instruction_pointer'], 16) == 0x1c2
    # Resolve the INT 28h entry in this producer. Its callback stub ends in
    # STI, HLT, IRET. Stop at IRET with the actual INT 28h return on the stack.
    def read(address, size):
        return _physical(debug, address, size, qemu=False)

    ip, cs = struct.unpack('<HH', read(0x28 * 4, 4))
    code = read(cs * 16 + ip, 7)
    assert code[:2] == b'\xfe\x38' and code[4:] == b'\xfb\xf4\xcf'
    address = dict(space='segmented', segment=f'0x{cs:04x}', offset=f'0x{ip+6:08x}')
    point = debug.call('breakpoints.create', dict(kind='execution', once=True, address=address))
    result = debug.run(timeout_ms=5000, guest_ms=750, fast_forward=True)
    assert result['outcome'] == 'breakpoint'
    assert result['session']['stop_reason']['breakpoint_id'] == point['breakpoint_id']
    ax = 0x0100 | (int(caller['general']['eax'], 16) & 0xff)
    return _console_frame(debug, psp, ax)


def _console_frame(debug, psp, expected_ax):
    # A matching idle IRET alone also occurs inside the old host-only callback.
    def read(address, size):
        return _physical(debug, address, size, qemu=False)

    ip, cs = struct.unpack('<HH', read(0x28 * 4, 4))
    registers = debug.registers()
    assert registers['cpu_mode'] == 'real'
    assert int(registers['segments']['cs'], 16) == cs
    assert int(registers['instruction_pointer'], 16) == ip + 6
    ss = int(registers['segments']['ss'], 16)
    sp = int(registers['general']['esp'], 16) & 0xffff
    stack = read(ss * 16 + sp, 12)
    target, segment, _, ax, caller_ip, caller_cs = struct.unpack('<6H', stack)
    dos_ip, dos_cs = struct.unpack('<HH', read(0x21 * 4, 4))
    assert read(cs * 16 + ip + 6, 1) == b'\xcf'
    assert (segment, target) == (dos_cs, dos_ip + 24)
    assert read(segment * 16 + target - 2, 5) == bytes.fromhex('cd28 58 eb e6')
    assert (ax, caller_ip, caller_cs) == (expected_ax, 0x1c6, psp)
    assert read(psp * 16 + caller_ip - 4, 4) == bytes.fromhex('b401 cd21')
    return dict(psp=psp, ax=expected_ax, idle=f'{cs:04x}:{ip+6:04x}', resume=f'{segment:04x}:{target:04x}',
                ss=ss, sp=sp, stack=stack.hex())


def _aperture_tags(project, checkpoint):
    """Diagnostic only. The DOSBox-X Memory component ends with a 1 GiB page table."""
    row = project.db.execute('SELECT data FROM debug_artifacts WHERE id=?',
                             (checkpoint['artifact'],)).fetchone()
    data = bytes(row['data'])
    assert sha256(data).hexdigest() == checkpoint['sha256']
    with ZipFile(BytesIO(data)) as archive:
        with archive.open('Memory') as stream:
            stream.seek(-0x40000 + 0xa0, 2)
            tags = stream.read(16)
    assert len(tags) == 16
    return tags.hex()


@pytest.mark.parametrize('case', ['snake-unprepared', 'five-dice-callback'])
def test_direct_dosbox_cold_restore(tmp_path, record_property, case):
    if os.environ.get('FDISBULL_REQUIRE_DOSBOX_DIRECT_COLD') != '1':
        pytest.skip('Select the strict direct DOSBox-X restore checks explicitly')
    backend = Path(os.environ['FDISBULL_DOSBOX']).expanduser().resolve(strict=True)
    assert backend.is_file() and os.access(backend, os.X_OK)
    record_property('emulator_sha256', digest(backend))
    snake = case == 'snake-unprepared'
    original, pin = (SNAKE, SNAKE_SHA) if snake else (DICE, DICE_SHA)
    assert digest(original) == pin
    directory = tmp_path / 'game'
    directory.mkdir()
    source = directory / original.name
    source.write_bytes(original.read_bytes())
    before = _tree(directory)
    database = tmp_path / 'direct.fdb'

    def launch(project):
        return project.debugger(str(backend), directory, backend='dosbox')

    with Project.create(database, source, image='mz' if snake else 'com') as project:
        project.analyze(max_instructions=6000)
        with launch(project) as debug:
            producer, first = debug.rpc.process, debug.run_id
            saved = _play_to_save(debug, snake, qemu=False)
            if snake:
                assert _physical(debug, 0x449, 1, qemu=False) == b'\x13'
                display = _rendered(project, debug, tmp_path, 'queued-turn')
            else:
                idle = _enter_console_idle(debug)
                record_property('idle_return', idle['resume'])
                record_property('guest_return_ip', '01c6')
                _idle_keyboard(debug, 'dosbox')
                assert _state(debug, snake, qemu=False) == saved
            checkpoint = debug.save_state('direct.sav')
            assert checkpoint['metadata']['format'] == 'dosbox-x-native'
            record_property('state_sha256', checkpoint['sha256'])
            record_property('saved_psp_identity', bool(checkpoint['metadata'].get('dos_process_identity')))
            if snake:
                tags = _aperture_tags(project, checkpoint)
                record_property('a000_page_handler_ids', tags)
                record_property('saved_vram_sha256', saved['screen_sha256'])
            expected = _finish_game(debug, snake, qemu=False)
    assert producer.poll() == 0 and _tree(directory) == before

    with Project(database) as project, launch(project) as debug:
        receiver, second = debug.rpc.process, debug.run_id
        assert first != second
        if snake:
            # A prepared graphics recipient would hide the direct-load defect.
            assert _physical(debug, 0x449, 1, qemu=False) == b'\x03'
        loaded = debug.load_state(checkpoint['artifact'])
        assert loaded['sha256'] == checkpoint['sha256']
        assert loaded['dos_process_identity_bound'] is True
        if not snake:
            assert _console_frame(debug, idle['psp'], idle['ax']) == idle
        if snake:
            # Compare all 64,000 indices before polling input, advancing time or
            # requesting a rendered frame. An all-FF page is a failed restore.
            mode = _physical(debug, 0x449, 1, qemu=False)
            pixels = _physical(debug, 0xa0000, 64000, qemu=False)
            record_property('immediate_mode', mode.hex())
            record_property('immediate_vram_sha256', sha256(pixels).hexdigest())
            record_property('immediate_ff_count', pixels.count(255))
            assert mode == b'\x13' and len(pixels) == 64000
            assert sha256(pixels).hexdigest() == saved['screen_sha256']
            assert all(3 <= tag <= 15 for tag in bytes.fromhex(tags))
        _idle_keyboard(debug, 'dosbox')
        assert _state(debug, snake, qemu=False) == saved
        if snake:
            _advance(debug, qemu=False, milliseconds=40)
            assert _rendered(project, debug, tmp_path, 'restored-turn') == display
            assert _state(debug, snake, qemu=False) == saved
        assert _finish_game(debug, snake, qemu=False) == expected
    assert receiver.poll() == 0
    with Project(database) as project:
        runs = project.debug_runs()['runs']
        assert len(runs) == 2 and {row['id'] for row in runs} == {first, second}
        assert all(row['ended'] and row['metadata']['source_sha256'] == pin for row in runs)
        assert project.debug_state_info(checkpoint['artifact'])['sha256'] == checkpoint['sha256']
    assert digest(original) == digest(source) == pin and _tree(directory) == before
    record_property('source_sha256', pin)
    record_property('guest_exit_code', 0)
