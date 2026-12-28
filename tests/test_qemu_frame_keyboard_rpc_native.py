"""Paired BIOS results for stopped frame key packets, with no timed input queue."""
import os
from pathlib import Path
import struct

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import assemble, digest
from test_qemu_clock_budget_native import clock_disk, clock_runtime
from test_qemu_dos_process_native import com_address, launch_options
from test_qemu_dosbox_keyboard_parity_native import _park
from test_qemu_dosbox_parity_native import _exit_code, _owned_process


_ASSEMBLY = r'''
bits 16
org 100h
    push cs
    pop ds
drain:
    mov ah,1
    int 16h
    jz ready
    xor ah,ah
    int 16h
    jmp drain
ready:
    nop
    xor ax,ax
    int 16h
    mov [key],ax
    mov ah,2
    int 16h
    and al,3
    mov [down],al
received:
    nop
wait_release:
    mov ah,2
    int 16h
    and al,3
    jnz wait_release
    mov [up],al
    mov ah,1
    int 16h
    jnz extra_key
    mov ax,4c2ah
    int 21h
extra_key:
    mov ax,4c01h
    int 21h
key: dw 0
down: db 0ffh
up: db 0ffh
db 'EDGE'
dw ready,received,key
'''


def _exercise(debug, offsets, qemu):
    if qemu:
        assert 'input.keyboard.frame_edges' in debug.call('agent.capabilities')['input']['keyboard_rpc']
        info = debug.dos_process_info()
        ready, received, data = (com_address(info, offset) for offset in offsets)
    else:
        ready, received, data = (debug.static_base + offset - 0x100 for offset in offsets)

    def sample():
        return debug.memory(data, length=4, **({'space': 'physical'} if qemu else {}))['hex']

    def keyboard(edges=None):
        method = 'input.keyboard.state' if edges is None else 'input.keyboard.frame_edges'
        args = dict(session_id=debug.session_id)
        if edges is not None:
            args['edges'] = edges
        result = debug.call(method, args)
        assert result['session_id'] == debug.session_id
        if edges is not None:
            assert result['accepted'] and result['delivery'] == 'hardware_edges_at_paused_boundary'
            if qemu:
                assert result['guest_consumed'] is None
        state = result['keyboard']
        assert state['pending_events'] == state['owned_keys'] == state['queued_guest_ms'] == 0
        assert 0 <= state['frame_edge_capacity'] <= 32
        return sorted(state['frame_keys'])

    _park(debug, ready, qemu=qemu)
    assert keyboard() == [] and sample() == '0000ffff'
    regs = debug.registers()
    revision = debug.call('input.keyboard.state')['state_revision']
    before = debug.clock_observe()['virtual_ns'] if qemu else None
    activate = [dict(key='shift', pressed=True), dict(key='a', pressed=True)]
    release = [dict(key='a', pressed=False), dict(key='shift', pressed=False)]
    assert keyboard(activate) == keyboard() == ['a', 'shift']
    accepted = debug.call('input.keyboard.state')['state_revision']
    assert accepted > revision
    # A refused two-edge packet must not deliver even the valid first key.
    with pytest.raises(ValueError):
        keyboard([dict(key='b', pressed=True), dict(key='a', pressed=True)])
    assert keyboard() == ['a', 'shift'] and sample() == '0000ffff'
    after = debug.registers()
    if not qemu:
        # DOSBox-X embeds the accepted input revision in its register reply.
        # A rejected packet does not mutate that revision.
        assert after.pop('state_revision') == accepted == regs.pop('state_revision') + 1
    assert after == regs
    if qemu:
        assert debug.clock_observe()['virtual_ns'] == before
    _park(debug, received, qemu=qemu)
    held_sample = sample()
    assert held_sample == '411e02ff'
    assert keyboard(release) == keyboard() == [] and sample() == held_sample
    result = debug.run(timeout_ms=10000, **({} if qemu else {'fast_forward': True}))
    assert _exit_code(result, qemu=qemu) == 42
    return held_sample


def test_paired_paused_keyboard_is_atomic_and_consumed_once(tmp_path, clock_runtime, clock_disk, record_property):
    configured = os.environ.get('FDISBULL_DOSBOX')
    if not configured:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_PAIRED_KEYBOARD') == '1':
            pytest.fail('The paired frame edge check requires FDISBULL_DOSBOX')
        pytest.skip('Select FDISBULL_DOSBOX for the paired frame edge check')
    dosbox = Path(configured).resolve(strict=True)
    code = assemble(tmp_path, 'key-edge', _ASSEMBLY, clock_runtime['nasm'])
    assert code[-10:-6] == b'EDGE'
    offsets = struct.unpack('<3H', code[-6:])
    source = tmp_path / 'EDGES.COM'
    source.write_bytes(code)
    record_property('source_sha256', digest(source))
    record_property('boot_sha256', clock_disk['prepared_sha256'])
    record_property('dosbox_sha256', digest(dosbox))
    record_property('qemu_sha256', digest(clock_runtime['executable']))
    with Project.create(tmp_path / 'edges.fdb', source, image='com') as project:
        project.analyze(max_instructions=128)
        for qemu in (False, True):
            options = launch_options(clock_runtime, clock_disk, qemu_clock='virtual') if qemu else {'backend': 'dosbox'}
            executable = clock_runtime['executable'] if qemu else dosbox
            with project.debugger(str(executable), tmp_path, **options) as debug:
                owner = _owned_process(debug, qemu=qemu)
                sample = _exercise(debug, offsets, qemu)
                record_property(('qemu' if qemu else 'dosbox') + '_frame_bios_sample', sample)
            assert owner.poll() == 0
    assert source.read_bytes() == code and digest(clock_disk['image']) == clock_disk['prepared_sha256']
