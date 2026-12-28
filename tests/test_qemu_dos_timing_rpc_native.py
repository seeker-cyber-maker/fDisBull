"""Stopped guest timing measured by the same authored BIOS tick counter."""
import os
from pathlib import Path
import struct

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import assemble, digest
from support.qemu_clock_fixture import PIT_INPUT_HZ
from test_qemu_clock_budget_native import clock_disk, clock_runtime
from test_qemu_dos_process_native import com_address, launch_options
from test_qemu_dosbox_keyboard_parity_native import _park
from test_qemu_dosbox_parity_native import _exit_code, _owned_process


_ASSEMBLY = r'''
bits 16
org 100h
    push cs
    pop ds
    mov ax,40h
    mov es,ax
    sti
    mov bx,[es:6ch]
synchronize:
    hlt
    cmp bx,[es:6ch]
    je synchronize
    mov bx,[es:6ch]
ready:
    nop
wait_tick:
    hlt
    cmp bx,[es:6ch]
    je wait_tick
    mov bx,[es:6ch]
    inc byte [ticks]
    cmp byte [ticks],2
    jb wait_tick
complete:
    nop
    mov ax,4c2ah
    int 21h
ticks: db 0
db 'TICK'
dw ready,complete,ticks
'''


def _analyze(project, offsets):
    # An interrupt wakes HLT. Give the static disassembler the two exact
    # resume locations from the authored symbol footer.
    base = project.regions(1)[0].start
    for offset in offsets[:2]:
        project.analyze(start=hex(base + offset - 0x100), max_instructions=1)


def _exercise(debug, qemu, offsets):
    if qemu:
        info = debug.dos_process_info()
        ready, complete, data = (com_address(info, address) for address in offsets)
    else:
        ready, complete, data = (debug.static_base + address - 0x100 for address in offsets)

    def read():
        return debug.memory(data, length=1, **({'space': 'physical'} if qemu else {}))['hex']

    def timing():
        result = debug.call('execution.timing', dict(session_id=debug.session_id))
        assert result['session_id'] == debug.session_id
        assert type(result['guest_ticks']) is int and result['guest_ticks'] >= 0
        if qemu:
            assert result['guest_ticks_source'] == 'QEMU_CLOCK_VIRTUAL' and result['guest_ticks_unit'] == 'ms'
            assert result['virtual_ns'] // 1_000_000 == result['guest_ticks']
            assert result['fast_forward'] is None and result['cpu_cycle_max'] is None
            assert result['virtual_ns'] == debug.clock_observe()['virtual_ns']
        else:
            assert type(result['fast_forward']) is bool
            # Older stable and layers binaries return just ticks and speed.
            if 'cpu_cycle_max' in result:
                assert type(result['cpu_cycle_max']) is int
        return result

    _park(debug, ready, qemu=qemu)
    assert read() == '00'
    if qemu:
        caps = debug.call('agent.capabilities')['timing']
        assert caps['guest_ticks'] and not caps['fast_forward']
        with pytest.raises(ValueError, match='read-only'):
            debug.call('execution.timing', dict(fast_forward=True))
        before_save = timing()
        saved = debug.save_state()
        first = debug.vm.process
        assert debug.load_state(saved['artifact'])['source_binding_restored']
        assert first.poll() == 0
        with pytest.raises(ValueError, match='session'):
            debug.call('execution.timing', dict(session_id=before_save['session_id']))
    first = timing()
    again = timing()
    assert first['guest_ticks'] == again['guest_ticks']
    assert first['state_revision'] == again['state_revision']
    if qemu:
        assert first['clock_epoch'] != before_save['clock_epoch']
        assert first['virtual_ns'] == before_save['virtual_ns']
        assert first['clock_epoch'] == again['clock_epoch']
    _park(debug, complete, qemu=qemu)
    observed = timing()
    assert read() == '02'
    delta = observed['guest_ticks'] - first['guest_ticks']
    # Two BIOS periods, from one IRQ0 observation to the third. Allow the
    # projection to milliseconds and interrupt service to shift either end.
    assert abs(delta - 2 * 65536 * 1000 / PIT_INPUT_HZ) <= 3, delta
    if qemu:
        assert first['clock_epoch'] == observed['clock_epoch']
        assert observed['clock_sequence'] > again['clock_sequence']
    assert _exit_code(debug.run(timeout_ms=10000), qemu=qemu) == 42
    return delta


def test_virtual_clock_and_dosbox_measure_two_bios_ticks(tmp_path, clock_runtime, clock_disk, record_property):
    configured = os.environ.get('FDISBULL_DOSBOX')
    tool = os.environ.get('FDISBULL_QEMU_IMG')
    if not configured or not tool:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1':
            pytest.fail('Paired timing requires FDISBULL_DOSBOX and FDISBULL_QEMU_IMG')
        pytest.skip('Select FDISBULL_DOSBOX and FDISBULL_QEMU_IMG for the paired timing check')
    dosbox = Path(configured).resolve(strict=True)
    code = assemble(tmp_path, 'tick-count', _ASSEMBLY, clock_runtime['nasm'])
    assert code[-10:-6] == b'TICK'
    offsets = struct.unpack('<3H', code[-6:])
    source = tmp_path / 'TICK.COM'
    source.write_bytes(code)
    record_property('source_sha256', digest(source))
    record_property('boot_sha256', clock_disk['prepared_sha256'])
    record_property('dosbox_sha256', digest(dosbox))
    record_property('qemu_sha256', digest(clock_runtime['executable']))
    record_property('qemu_img_sha256', digest(tool))
    with Project.create(tmp_path / 'timing.fdb', source, image='com') as project:
        _analyze(project, offsets)
        for qemu in (False, True):
            options = launch_options(clock_runtime, clock_disk, qemu_clock='virtual',
                                     qemu_checkpoint_tool=tool) if qemu else {'backend': 'dosbox'}
            executable = clock_runtime['executable'] if qemu else dosbox
            with project.debugger(str(executable), tmp_path, **options) as debug:
                owner = _owned_process(debug, qemu=qemu)
                elapsed = _exercise(debug, qemu, offsets)
                receiver = _owned_process(debug, qemu=qemu)
                record_property(('qemu' if qemu else 'dosbox') + '_two_bios_ticks_ms', elapsed)
            assert owner.poll() == 0 and receiver.poll() == 0
    assert source.read_bytes() == code and digest(clock_disk['image']) == clock_disk['prepared_sha256']
