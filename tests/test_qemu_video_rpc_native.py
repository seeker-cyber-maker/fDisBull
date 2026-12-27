"""A shared client reads two authored Mode 13h pictures without GUI capture."""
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

_PROGRAM = r'''
bits 16
org 100h
    mov ax, 13h
    int 10h
    push cs
    pop ds
    cld
    mov dx, 03c8h
    mov al, 1
    out dx, al
    inc dx
    mov si, palette
    mov cx, 12
    rep outsb
    mov ax, 0a000h
    mov es, ax
    xor di, di
    mov ax, 0101h
    mov bx, 4
band:
    mov cx, 8000
    rep stosw
    add ax, 0101h
    dec bx
    jnz band
first:
    cmp byte [cs:signal], 0
    je first
    xor di, di
    mov ax, 0404h
    mov bx, 4
reverse:
    mov cx, 8000
    rep stosw
    sub ax, 0101h
    dec bx
    jnz reverse
second:
    cmp byte [cs:signal], 1
    je second
    mov ax, 3
    int 10h
    mov ax, 4c2ah
    int 21h
palette: db 63,0,0, 0,63,0, 0,0,63, 63,63,63
signal: db 0
db 'RGB1'
dw first, second, signal
'''

_RGB = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255)]
_POINTS = [[319, 199], [0, 0], [2, 49], [3, 50], [4, 99], [5, 100], [6, 149], [7, 150], [0, 0]]


def _picture(debug, colors, *, qemu, advance=True):
    sid = debug.session_id
    request = dict(session_id=sid)
    frame = None
    if advance:
        # Complete the in-progress scanout, then ask for one full, static scanout.
        for _ in range(2):
            frame = debug.call('frame.step', request)
            assert frame['completed'] is True and frame['session_id'] == sid
    samples = debug.call('video.probe', dict(request, points=_POINTS))
    assert samples['samples'] == [dict(x=x, y=y, rgb=list(colors[y // 50])) for x, y in _POINTS]
    if frame:
        for field in ('frame_id', 'mode_id'):
            assert frame[field] == samples[field]
    expected = b''.join(bytes((*rgb, 255)) * 16000 for rgb in colors)
    for encoding in ('png', 'png-indexed'):
        wire = debug.call('video.screenshot', dict(request, encoding=encoding))
        image = decode_frame_rgba(wire)
        assert image.metadata['transport']['encoding'] == encoding
        assert (image.width, image.height) == (320, 200)
        assert image.pixels == expected
        assert image.sha256 == sha256(expected).hexdigest()
        for field in ('session_id', 'frame_id', 'mode_id', 'state_revision'):
            assert image.metadata[field] == samples[field]
        if qemu:
            assert image.metadata['frame_identity'] == samples['frame_identity']
            assert image.metadata['completed_source_raster'] is True
            assert image.metadata['atomic'] is False and image.metadata['application_frame_complete'] is None
            assert image.metadata['legacy_phase_equivalence'] is None
    return image.sha256, samples


def _exercise(debug, labels, qemu, record_property):
    if qemu:
        methods = debug.call('agent.capabilities')['video']
        assert set(methods['methods']) == {'video.probe', 'video.screenshot', 'frame.step'}
        assert {'png', 'png-indexed'} <= set(methods['screenshot_encodings'])
        assert methods['requires_retained_source_raster'] and not methods['completed_guest_frames']
        info = debug.dos_process_info()
        first, second = [com_address(info, offset) for offset in labels[:2]]
    else:
        first, second = [debug.static_base + offset - 0x100 for offset in labels[:2]]
    _park(debug, first, qemu=qemu)
    if qemu:
        _settle_boot_events(debug)
        debug.video_frame_start()
    regs = debug.call('state.get_registers')
    signal = dict(space='segmented', segment=regs['segments']['cs'], offset=f'0x{labels[2]:08x}')

    def next_page(old):
        debug.call('memory.write', dict(address=signal, expected_sha256=sha256(bytes([old])).hexdigest(),
                                        data_base64=b64encode(bytes([old+1])).decode('ascii')))

    initial, old = _picture(debug, _RGB, qemu=qemu)
    if qemu:
        saved = debug.call('state.save', dict(session_id=debug.session_id))
        record_property('video_checkpoint_sha256', saved['sha256'])
    next_page(0)
    _park(debug, second, qemu=qemu)
    changed, new = _picture(debug, _RGB[::-1], qemu=qemu)
    assert old['mode_id'] == new['mode_id'] and old['frame_id'] < new['frame_id'] and initial != changed
    if qemu:
        prior, original = debug.session_id, debug.vm.process
        loaded = debug.call('state.load', dict(session_id=prior, artifact=saved['artifact'], sha256=saved['sha256']))
        assert loaded['session_id'] == debug.session_id != prior and original.poll() == 0
        for method in ('video.screenshot', 'video.probe', 'frame.step'):
            with pytest.raises(ValueError, match='another session'):
                debug.call(method, dict(session_id=prior))
        restored, actual = _picture(debug, _RGB, qemu=True, advance=False)
        assert restored == initial and actual['frame_id'] == old['frame_id']
        assert actual['frame_identity']['owner_lifetime'] != old['frame_identity']['owner_lifetime']
        assert actual['captured_ns'] == old['captured_ns']
        next_page(0)
        _park(debug, second, qemu=True)
        replay, _ = _picture(debug, _RGB[::-1], qemu=True)
        assert replay == changed
        record_property('restored_video_rgba_sha256', restored)
        record_property('replayed_video_rgba_sha256', replay)
    next_page(1)
    returned = debug.run(timeout_ms=10000, **({} if qemu else {'fast_forward': True}))
    assert _exit_code(returned, qemu=qemu) == 42
    return initial, changed


def test_shared_frame_calls_and_retained_pixels_survive_restore(tmp_path, clock_runtime, clock_disk, record_property):
    configured, tool = os.environ.get('FDISBULL_DOSBOX'), os.environ.get('FDISBULL_QEMU_IMG')
    if not configured or not tool:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_CLOCK') == '1':
            pytest.fail('The paired video client needs FDISBULL_DOSBOX and FDISBULL_QEMU_IMG')
        pytest.skip('Select the paired DOS video client inputs')
    dosbox = Path(configured).resolve(strict=True)
    code = assemble(tmp_path, 'raster-pair', _PROGRAM, clock_runtime['nasm'])
    assert code[-10:-6] == b'RGB1'
    labels = struct.unpack('<3H', code[-6:])
    binary = tmp_path / 'RGB.COM'
    binary.write_bytes(code)
    for name, file in [('source', binary), ('dosbox', dosbox), ('qemu', clock_runtime['executable']),
                       ('boot', clock_disk['image']), ('qemu_img', Path(tool))]:
        record_property(name + '_sha256', digest(file))
    samples = []
    with Project.create(tmp_path / 'raster.fdb', binary, image='com') as project:
        project.analyze(max_instructions=128)
        for qemu in (False, True):
            options = (launch_options(clock_runtime, clock_disk, qemu_clock='virtual',
                        qemu_retrace='precise', qemu_checkpoint_tool=tool) if qemu else dict(backend='dosbox'))
            with project.debugger(str(clock_runtime['executable'] if qemu else dosbox), tmp_path, **options) as debug:
                first = _owned_process(debug, qemu=qemu)
                samples.append(_exercise(debug, labels, qemu, record_property))
                last = _owned_process(debug, qemu=qemu)
            assert first.poll() == last.poll() == 0
    assert samples[0] == samples[1]
    assert binary.read_bytes() == code and digest(clock_disk['image']) == clock_disk['prepared_sha256']
    record_property('paired_video_first_rgba_sha256', samples[0][0])
    record_property('paired_video_second_rgba_sha256', samples[0][1])
