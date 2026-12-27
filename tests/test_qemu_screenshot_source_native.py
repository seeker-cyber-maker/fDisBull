"""Compare an authored full-screen redraw before, during and after layer suspension."""
from base64 import b64encode
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import struct

from PIL import Image
import pytest

from fdisbull.project import Project
from fdisbull.screenshot_hooks import ScreenshotHookError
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
    xor al, al
    out dx, al
    inc dx
    mov si, palette
    mov cx, 6
    rep outsb
    mov ax, 0a000h
    mov es, ax
paint:
    mov al, [color]
    mov ah, al
    xor di, di
    mov cx, 32000
    rep stosw
ready:
    cmp byte [done], 0
    je paint
    mov ax, 3
    int 10h
    mov ax, 4c2ah
    int 21h
palette: db 0,0,0,63,0,0
color: db 1
done: db 0
db 'HOK1'
dw paint, ready, color, done
'''


def _pixels(project, artifact, rgb):
    png, = project.db.execute('SELECT data FROM debug_artifacts WHERE id=?', (artifact,)).fetchone()
    with Image.open(BytesIO(png)) as image:
        assert image.format == 'PNG' and image.size == (320, 200)
        data = image.convert('RGB').tobytes()
    assert data == bytes(rgb) * 64000
    return sha256(data).hexdigest()


def _exercise(project, debug, layer, labels, qemu, record_property):
    paint, ready, _, done = labels

    def address(offset):
        if qemu:
            return com_address(debug.dos_process_info(), offset)
        return debug.static_base + offset - 0x100

    debug.layers([layer])
    _park(debug, address(ready), qemu=qemu)
    if qemu:
        _settle_boot_events(debug)
        caps = debug.call('agent.capabilities')['native_capabilities']['screenshot_source_advance']
        assert (caps['minimum'], caps['maximum']) == (2, 128)
        debug.video_frame_start()
    debug.screenshot_hooks(dict(require_fresh_frame=False))

    def hidden(name):
        if qemu:
            image = debug.screenshot(name, advance_source_frames=3)
        else:
            debug.run(guest_ms=100, timeout_ms=5000, fast_forward=True)
            image = debug.screenshot(name, hooks=False)
        return _pixels(project, image['artifact'], (0, 0, 0))

    black = hidden('before.png')
    options = dict(require_fresh_frame=not qemu, suspend_layers=[layer],
                   post=[dict(op='registers')], timeout_ms=10000)
    if not qemu:
        options['pre'] = [dict(op='run', guest_ms=100, timeout_ms=5000, fast_forward=True)]
    policy = debug.screenshot_hooks(options)
    if qemu:
        # A real stop must be reported without a follow-up advance or PNG.
        point = debug.breakpoint(address(paint))
        try:
            with pytest.raises(ScreenshotHookError) as failure:
                debug.screenshot('interrupted.png', advance_source_frames=3)
            report = failure.value.result
            assert report['capture'] is None and report['restore'] == dict(ok=True, active=[layer])
            trace = report['source_preparation']
            assert not trace['completed'] and point['breakpoint_id'] in trace['last_stop']['breakpoint_ids']
            assert not project.db.execute("SELECT 1 FROM debug_artifacts WHERE name='interrupted.png'").fetchone()
        finally:
            debug.delete_breakpoint(point['breakpoint_id'])

    step = dict(op='screenshot', name='visible.png')
    if qemu:
        step['advance_source_frames'] = 3
    result = debug.script(dict(format='fdisbull-script-1', steps=[step], **({'backend': 'qemu-dos'} if qemu else {})))
    assert result['ok'], result
    image = result['steps'][0]['result']
    report, meta = image['screenshot_hooks'], image['metadata']
    assert report['policy'] == policy['id'] and report['capture_layers'] == []
    assert report['ok'] and report['post']['ok'] and report['restore'] == dict(ok=True, active=[layer])
    assert debug.layers()['active'] == [layer]
    red = _pixels(project, image['artifact'], (255, 0, 0))
    if qemu:
        progress = meta['screenshot_hooks']['source_preparation']
        assert report['source_preparation'] == progress and len(progress['completed']) == 3
        before = progress['before']
        assert meta['frame_id'] == before['frame_sequence'] + 3
        assert meta['frame_identity'] == progress['completed'][-1]['frame_identity']
        assert meta['frame']['first-sample-ns'] > before['observed_ns']
        assert meta['completed_source_raster'] and meta['pixel_sha256'] == red
        assert meta['completed_guest_frame'] is None and meta['application_frame_complete'] is None
        record_property('source_hook_frame_ids', ','.join(str(i['frame_identity']['frame_id'])
                                                        for i in progress['completed']))
    else:
        assert meta['frame_id'] > meta['screenshot_hooks']['before_frame_id']
    debug.screenshot_hooks(dict(require_fresh_frame=False))
    assert hidden('after.png') == black
    assert debug.layers()['active'] == [layer]
    # End the layer comparison before sending the ordinary-RAM exit signal.
    assert debug.layers([])['active'] == []
    regs = debug.call('state.get_registers')
    command = dict(space='segmented', segment=regs['segments']['cs'], offset=f'0x{done:08x}')
    debug.call('memory.write', dict(address=command, expected_sha256=sha256(b'\0').hexdigest(),
                                   data_base64=b64encode(b'\x01').decode('ascii')))
    stop = debug.run(timeout_ms=5000, **({} if qemu else {'fast_forward': True}))
    assert _exit_code(stop, qemu=qemu) == 42
    return image['artifact'], black, red


def test_fresh_hook_raster_matches_redraw_and_cleanup_on_both_backends(
        tmp_path, clock_runtime, clock_disk, record_property):
    selected = os.environ.get('FDISBULL_DOSBOX')
    if not selected:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_CLOCK') == '1':
            pytest.fail('Select DOSBox-X for the screenshot hook comparison')
        pytest.skip('Select the paired DOS screenshot runtimes')
    dosbox = Path(selected).resolve(strict=True)
    code = assemble(tmp_path, 'paint', _PROGRAM, clock_runtime['nasm'])
    assert code[-12:-8] == b'HOK1'
    labels = struct.unpack('<4H', code[-8:])
    binary, db = tmp_path / 'PAINT.COM', tmp_path / 'paint.fdb'
    binary.write_bytes(code)
    for label, file in [('source', binary), ('qemu', clock_runtime['executable']),
                        ('dosbox', dosbox), ('boot', clock_disk['image'])]:
        record_property(label + '_sha256', digest(file))
    samples = []
    with Project.create(db, binary, image='com') as project:
        project.analyze(max_instructions=96)
        data = hex(project.regions(1)[0].start + labels[2] - 0x100)
        layer = project.debug_layer('Black paint', kind='ram',
                    patches=[dict(address=data, expected_hex='01', data_hex='00')])['layer']
        for qemu in (False, True):
            options = (launch_options(clock_runtime, clock_disk, qemu_clock='virtual',
                                      qemu_retrace='precise') if qemu else dict(backend='dosbox'))
            with project.debugger(str(clock_runtime['executable'] if qemu else dosbox), tmp_path, **options) as debug:
                owner = _owned_process(debug, qemu=qemu)
                samples.append(_exercise(project, debug, layer, labels, qemu, record_property))
            assert owner.poll() == 0
    assert samples[0][1:] == samples[1][1:]
    with Project(db) as project:
        for artifact, black, red in samples:
            assert _pixels(project, artifact, (255, 0, 0)) == red
        assert project.regions(1)[0].data[:len(code)] == code
    assert binary.read_bytes() == code and digest(clock_disk['image']) == clock_disk['prepared_sha256']
    record_property('source_hook_black_sha256', samples[0][1])
    record_property('source_hook_red_sha256', samples[0][2])
