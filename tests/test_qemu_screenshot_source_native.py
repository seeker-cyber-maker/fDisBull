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


def _palette_parts(page):
    """Draw the paired VGA fixture once, then let the guest update only index 1."""
    from support.dos_vga_pages import BANKED_PAGE, PALETTE_DATA, PLANAR_SETUP
    from test_qemu_dosbox_vga_modes_native import _DAC

    assert page in ('planar', 'banked')
    setup = PLANAR_SETUP if page == 'planar' else '    call banked_page'
    colors = ','.join(str(component) for color in _DAC for component in color)
    paint = """    mov al,[color]
    cmp al,[previous]
    je .painted
    mov [previous],al
    mov dx,3c8h
    mov al,1
    out dx,al
    inc dx
    mov al,[color]
    neg al
    and al,63
    out dx,al
    xor al,al
    out dx,al
    out dx,al
.painted:"""
    support = f"""banked_page:
{BANKED_PAGE}
palette:
{PALETTE_DATA}
colors: db {colors}
previous: db 0ffh"""
    return setup, paint, support


def _palette_program(page):
    setup, paint, support = _palette_parts(page)
    return f"""
bits 16
org 100h
{setup}
paint:
{paint}
ready:
    cmp byte [done],0
    je paint
    mov ax,3
    int 10h
    mov ax,4c2ah
    int 21h
{support}
color: db 1
done: db 0
db 'HOK1'
dw paint,ready,color,done
"""


def _expected_raster(page, rgb):
    if page == 'mode13':
        return bytes(rgb) * 64000
    from test_qemu_dosbox_vga_modes_native import _RGB, _expected_pixels
    colors = list(_RGB)
    colors[1] = bytes(rgb)
    return _expected_pixels(page, 640, 480, colors)


def _pixels(project, artifact, rgb, page='mode13'):
    png, = project.db.execute('SELECT data FROM debug_artifacts WHERE id=?', (artifact,)).fetchone()
    with Image.open(BytesIO(png)) as image:
        assert image.format == 'PNG'
        assert image.size == ((320, 200) if page == 'mode13' else (640, 480))
        data = image.convert('RGB').tobytes()
    assert data == _expected_raster(page, rgb)
    return sha256(data).hexdigest()


def _exercise(project, debug, layer, labels, qemu, record_property, page):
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
        return _pixels(project, image['artifact'], (0, 0, 0), page)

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
    red = _pixels(project, image['artifact'], (255, 0, 0), page)
    assert black != red
    if qemu:
        progress = meta['screenshot_hooks']['source_preparation']
        assert report['source_preparation'] == progress and len(progress['completed']) == 3
        before = progress['before']
        assert meta['frame_id'] == before['frame_sequence'] + 3
        assert meta['frame_identity'] == progress['completed'][-1]['frame_identity']
        assert meta['frame']['first-sample-ns'] > before['observed_ns']
        assert meta['completed_source_raster'] and meta['pixel_sha256'] == red
        if page != 'mode13':
            layout = 'vga-mode12' if page == 'planar' else 'vbe-banked-101'
            assert meta['frame']['scanout-layout'] == layout
            assert meta['scanout_layout'] == layout
            for sample in progress['completed']:
                assert sample['raster_mode'] == dict(scanout_layout=layout, width=640, height=480,
                                                    mode_id=meta['mode_id'], frame_profile=meta['frame_profile'])
            record_property('source_hook_layout', layout)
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
    _compare(tmp_path, clock_runtime, clock_disk, record_property, 'mode13')


@pytest.mark.parametrize('page', ['planar', 'banked'])
def test_fresh_hook_palette_across_high_resolution_layouts(
        tmp_path, clock_runtime, clock_disk, record_property, page):
    _compare(tmp_path, clock_runtime, clock_disk, record_property, page)


def _compare(tmp_path, clock_runtime, clock_disk, record_property, page):
    selected = os.environ.get('FDISBULL_DOSBOX')
    if not selected:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_CLOCK') == '1':
            pytest.fail('Select DOSBox-X for the screenshot hook comparison')
        pytest.skip('Select the paired DOS screenshot runtimes')
    dosbox = Path(selected).resolve(strict=True)
    program = _PROGRAM if page == 'mode13' else _palette_program(page)
    code = assemble(tmp_path, 'paint', program, clock_runtime['nasm'])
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
            if qemu and page != 'mode13':
                options.update(qemu_video_source_profile='vga-640x480',
                               qemu_checkpoint_tool=os.environ['FDISBULL_QEMU_IMG'])
            with project.debugger(str(clock_runtime['executable'] if qemu else dosbox), tmp_path, **options) as debug:
                owner = _owned_process(debug, qemu=qemu)
                samples.append(_exercise(project, debug, layer, labels, qemu, record_property, page))
            assert owner.poll() == 0
    assert samples[0][1:] == samples[1][1:]
    with Project(db) as project:
        for artifact, black, red in samples:
            assert _pixels(project, artifact, (255, 0, 0), page) == red
        assert project.regions(1)[0].data[:len(code)] == code
    assert binary.read_bytes() == code and digest(clock_disk['image']) == clock_disk['prepared_sha256']
    record_property('source_hook_black_sha256', samples[0][1])
    record_property('source_hook_red_sha256', samples[0][2])
