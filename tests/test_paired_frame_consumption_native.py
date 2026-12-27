"""One physical Shift+A, one BIOS character, two separately gated screen updates."""
from base64 import b64encode
from hashlib import sha256
import os
from pathlib import Path
import struct

import pytest

from fdisbull.project import Project
from fdisbull.screenshot_codecs import decode_frame_rgba
from support.dos_process_fixture import assemble, digest
from test_qemu_clock_budget_native import clock_disk, clock_runtime
from test_qemu_dos_mouse_coordinate_native import _settle_boot_events
from test_qemu_dos_process_native import com_address, launch_options
from test_qemu_dosbox_keyboard_parity_native import _park
from test_qemu_dosbox_parity_native import _exit_code, _owned_process
from test_qemu_video_rpc_native import _picture, _RGB


_PROGRAM = r'''
bits 16
org 100h
    mov ax,13h
    int 10h
    push cs
    pop ds
    cld
    mov dx,03c8h
    mov al,1
    out dx,al
    inc dx
    mov si,palette
    mov cx,9
    rep outsb
    mov ax,0a000h
    mov es,ax
    xor di,di
    mov ax,0101h
    mov cx,32000
    rep stosw
drain:
    mov ah,1
    int 16h
    jz ready
    xor ah,ah
    int 16h
    jmp drain
ready:
    cmp byte [cs:gate],0
    je ready
    xor ax,ax
    int 16h
    mov [cs:key],ax
    inc byte [cs:consumed]
    mov ah,2
    int 16h
    and al,3
    mov [cs:down],al
    mov ax,0a000h
    mov es,ax
    cld
    xor di,di
    mov ax,0202h
    mov cx,16000
    rep stosw
    mov byte [cs:phase],1
half:
    nop
release_wait:
    mov ah,2
    int 16h
    and al,3
    jnz release_wait
    mov [cs:up],al
    call check_empty
partial:
    cmp byte [cs:gate],1
    je partial
    call check_empty
    mov ax,0a000h
    mov es,ax
    cld
    mov di,32000
    mov ax,0303h
    mov cx,16000
    rep stosw
    mov byte [cs:phase],2
finished:
    cmp byte [cs:gate],2
    je finished
    call check_empty
    mov ax,3
    int 10h
    mov ax,4c2ah
    int 21h
check_empty:
    mov ah,1
    int 16h
    jz empty
    xor ah,ah
    int 16h
    inc byte [cs:consumed]
    mov ax,4c01h
    int 21h
empty:
    ret
palette: db 63,0,0, 0,63,0, 0,0,63
key: dw 0
consumed: db 0
down: db 0ffh
up: db 0ffh
phase: db 0
gate: db 0
db 'DRAW'
dw ready,half,partial,finished,key,gate
'''


def _exercise(debug, offsets, qemu, record_property):
    tag = 'qemu_' if qemu else 'dosbox_'
    sid = debug.session_id
    info = debug.dos_process_info() if qemu else None

    def address(offset):
        return com_address(info, offset) if qemu else debug.static_base + offset - 0x100

    ready, half, partial, finished, key, gate = offsets

    def witness():
        data = debug.memory(address(key), length=7, **({'space': 'physical'} if qemu else {}))
        return struct.unpack('<H5B', bytes.fromhex(data['hex']))

    def keyboard(edges=None):
        if edges is None:
            reply = debug.call('input.keyboard.state', dict(session_id=sid))
        else:
            reply = debug.call('input.keyboard.frame_edges', dict(session_id=sid, edges=edges))
            assert reply['accepted'] and reply['delivery'] == 'hardware_edges_at_paused_boundary'
            if qemu:
                assert reply['guest_consumed'] is None
        assert reply['session_id'] == sid
        state = reply['keyboard']
        assert state['pending_events'] == state['owned_keys'] == state['queued_guest_ms'] == 0
        return sorted(state['frame_keys'])

    def observe(colors, *, held=False):
        # Re-read the retained frame without another step or input request.
        keys = ['a', 'shift'] if held else []
        assert keyboard() == keys
        before = witness()
        clock = debug.clock_observe()['virtual_ns'] if qemu else None
        first = _picture(debug, colors, qemu=qemu, advance=False)
        again = _picture(debug, colors, qemu=qemu, advance=False)
        assert first[0] == again[0]
        for field in ('session_id', 'mode_id', 'frame_id', 'state_revision', 'samples'):
            assert first[1][field] == again[1][field]
        if qemu:
            assert debug.clock_observe()['virtual_ns'] == clock
            assert first[1]['frame_identity'] == again[1]['frame_identity']
        assert keyboard() == keys and witness() == before
        return first

    _park(debug, address(ready), qemu=qemu)
    if qemu:
        _settle_boot_events(debug)  # Existing boot event barrier only, before the experiment.
        debug.video_frame_start()
    cs = debug.call('state.get_registers')['segments']['cs']

    def advance_gate(old):
        assert witness()[-1] == old
        debug.call('memory.write', dict(
            address=dict(space='segmented', segment=cs, offset=f'0x{gate:08x}'),
            expected_sha256=sha256(bytes([old])).hexdigest(),
            data_base64=b64encode(bytes([old + 1])).decode('ascii')))
        assert witness()[-1] == old + 1

    red, green, blue = _RGB[:3]
    initial = [red] * 4
    midway = [green, green, red, red]
    final = [green, green, blue, blue]
    base, origin = _picture(debug, initial, qemu=qemu)
    assert witness() == (0, 0, 255, 255, 0, 0) and keyboard() == []
    advance_gate(0)
    assert keyboard([dict(key='shift', pressed=True), dict(key='a', pressed=True)]) == ['a', 'shift']
    retained, paused = observe(initial, held=True)
    assert retained == base and paused['frame_id'] == origin['frame_id']
    assert paused['state_revision'] > origin['state_revision']
    assert witness() == (0, 0, 255, 255, 0, 1)

    _park(debug, address(half), qemu=qemu)
    assert witness() == (0x1e41, 1, 2, 255, 1, 1)
    assert keyboard([dict(key='a', pressed=False), dict(key='shift', pressed=False)]) == []
    _park(debug, address(partial), qemu=qemu)
    consumed = witness()
    assert consumed == (0x1e41, 1, 2, 0, 1, 1)

    # The first requested completion can finish a raster begun before the
    # top half changed. Record its own pixels without imposing phase equality.
    step = debug.call('frame.step', dict(session_id=sid))
    assert step['completed'] and step['session_id'] == sid
    points = [[0, 0], [319, 99], [0, 100], [319, 199]]
    probe = debug.call('video.probe', dict(session_id=sid, points=points))
    first = decode_frame_rgba(debug.call('video.screenshot', dict(session_id=sid, encoding='png')))
    assert (first.width, first.height) == (320, 200)
    assert step['frame_id'] == probe['frame_id'] == first.metadata['frame_id']
    assert probe['samples'] == [dict(x=x, y=y, rgb=list(first.pixel(x, y)[:3])) for x, y in points]
    assert first.pixels[32000*4:] == bytes((*red, 255)) * 32000
    assert witness() == consumed and keyboard() == []
    record_property(tag + 'first_step_rgba_sha256', first.sha256)

    # One entire scanout now occurs while the application remains half done.
    next_step = debug.call('frame.step', dict(session_id=sid))
    assert next_step['completed']
    middle, mid = observe(midway)
    assert next_step['frame_id'] == mid['frame_id'] and witness() == consumed
    advance_gate(1)
    _park(debug, address(finished), qemu=qemu)
    assert witness() == (0x1e41, 1, 2, 0, 2, 2)
    full, end = _picture(debug, final, qemu=qemu)
    repeated, fresh = observe(final)
    assert repeated == full and fresh['frame_id'] == end['frame_id']
    assert origin['mode_id'] == mid['mode_id'] == end['mode_id']
    ids = [origin['frame_id'], step['frame_id'], mid['frame_id'], end['frame_id']]
    assert ids == sorted(set(ids)) and len({base, middle, full}) == 3
    assert witness() == (0x1e41, 1, 2, 0, 2, 2) and keyboard() == []
    advance_gate(2)
    returned = debug.run(timeout_ms=10000, **({} if qemu else {'fast_forward': True}))
    assert _exit_code(returned, qemu=qemu) == 42
    record_property(tag + 'frame_ids', ','.join(map(str, ids)))
    record_property(tag + 'bios_ax', hex(consumed[0]))
    record_property(tag + 'guest_consumed', consumed[1])
    return base, middle, full


def test_paired_frame_consumption_and_partial_redraw(tmp_path, clock_runtime, clock_disk, record_property):
    selected = os.environ.get('FDISBULL_DOSBOX')
    if not selected:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_CLOCK') == '1':
            pytest.fail('Select DOSBox-X for the paired redraw witness')
        pytest.skip('Select the paired DOS frame runtimes')
    source = tmp_path / 'DRAW.COM'
    code = assemble(tmp_path, 'frame-consumption', _PROGRAM, clock_runtime['nasm'])
    assert code[-16:-12] == b'DRAW'
    offsets = struct.unpack('<6H', code[-12:])
    source.write_bytes(code)
    inputs = dict(source=source, dosbox=Path(selected).resolve(strict=True),
                  qemu=clock_runtime['executable'], boot=clock_disk['image'])
    pins = {key: digest(path) for key, path in inputs.items()}
    assert pins['boot'] == clock_disk['prepared_sha256']
    observed = []
    with Project.create(tmp_path / 'draw.fdb', source, image='com') as project:
        project.analyze(max_instructions=128)
        for qemu in (False, True):
            options = (launch_options(clock_runtime, clock_disk, qemu_clock='virtual',
                                      qemu_retrace='precise') if qemu else dict(backend='dosbox'))
            owner = None
            try:
                with project.debugger(str(inputs['qemu' if qemu else 'dosbox']), tmp_path, **options) as debug:
                    owner = _owned_process(debug, qemu=qemu)
                    assert owner.poll() is None
                    observed.append(_exercise(debug, offsets, qemu, record_property))
            finally:
                if owner is not None:
                    assert owner.poll() == 0
    assert observed[0] == observed[1]
    assert {key: digest(path) for key, path in inputs.items()} == pins
    for key, pin in pins.items():
        record_property(key + '_sha256', pin)
    for name, value in zip(('initial', 'partial', 'final'), observed[0], strict=True):
        record_property(name + '_rgba_sha256', value)
    record_property('owners_reaped', len(observed))
