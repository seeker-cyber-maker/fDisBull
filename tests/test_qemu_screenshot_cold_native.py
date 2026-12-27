"""Recover a held Shift, a paint layer and an open file in a second JSON server."""
from hashlib import sha256
import json
import struct
import time

import pytest

from fdisbull.freedos_runtime import runtime_info
from fdisbull.project import Project
from support.dos_process_fixture import assemble
from test_qemu_dos_workspace_native import _inputs
from test_qemu_game_cli_native import _end, _server
from test_qemu_screenshot_source_native import _expected_raster, _palette_parts, _pixels


def _program(page):
    if page == 'mode13':
        setup = """    mov ax, 13h
    int 10h
    mov dx, 03c8h
    xor al, al
    out dx, al
    inc dx
    mov si, palette
    mov cx, 6
    cld
    rep outsb
    mov ax, 0a000h
    mov es, ax"""
        paint = """    mov al, [color]
    mov ah, al
    xor di, di
    mov cx, 32000
    rep stosw"""
        support = 'palette: db 0,0,0,63,0,0'
    else:
        setup, paint, support = _palette_parts(page)
    return f'''
bits 16
org 100h
    push cs
    pop ds
drain:
    mov ah, 1
    int 16h
    jz open
    xor ah, ah
    int 16h
    jmp drain
open:
    mov dx, filename
    mov ax, 3d00h
    int 21h
    jc failed
    mov [handle], ax
    mov bx, ax
    mov cx, 2
    mov dx, buffer
    mov ah, 3fh
    int 21h
    jc failed
    cmp ax, 2
    jne failed
{setup}
paint:
{paint}
    mov ah, 2
    int 16h
    and al, 3
    mov [held], al
ready:
    mov ah, 1
    int 16h
    jz paint
    xor ah, ah
    int 16h
    mov [key], ax
    mov bx, [handle]
    mov cx, 2
    mov dx, buffer + 2
    mov ah, 3fh
    int 21h
    jc failed
    cmp ax, 2
    jne failed
    mov ah, 3eh
    int 21h
    jc failed
received:
    cmp word [key], 1e41h
    jne failed
    cmp word [buffer], 4241h
    jne failed
    cmp word [buffer+2], 4443h
    jne failed
    cmp byte [held], 2
    jne failed
release:
    mov ah, 2
    int 16h
    test al, 3
    jnz release
    mov ah, 1
    int 16h
    jnz failed
    mov ax, 3
    int 10h
    mov ax, 4c25h
    int 21h
failed:
    mov ax, 4c01h
    int 21h
filename: db 'DATA.BIN',0
{support}
color: db 1
handle: dw 0
buffer: dd 0
key: dw 0
held: db 0ffh
db 'EPO1'
dw ready, received, color, buffer
'''


def _live(invoke, run):
    def call(operation, **params):
        return invoke('debug-' + operation, run=run, **params)
    return call


def _reach(call, point):
    result = call('run', timeout_ms=10000)
    assert result['outcome'] == 'breakpoint', result
    assert point in result['session']['stop_reason']['breakpoint_ids']
    call('delete-breakpoint', breakpoint_id=point)


def _edges(call, *pairs):
    edges = [dict(key=k, pressed=v) for k, v in pairs]
    return sorted(call('frame-inputs', edges=edges)['held'])


def _snapshot(call, data, layer, page):
    frame = call('video-frame-observe')
    assert frame['completed_source_raster'] and frame['frame']['pixel-sha256'] == sha256(_expected_raster(page, (0, 0, 0))).hexdigest()
    keys = call('keyboard-state')['keyboard']
    assert keys['frame_keys'] == ['shift'] and call('layer-stack')['active'] == [layer]
    assert call('memory', address=data, length=7, space='physical')['hex'] == '41420000000002'
    regs = call('registers')
    return (dict(frame_id=frame['frame_id'], pixels=frame['frame']['pixel-sha256'],
                 captured=frame['frame']['completed-ns'], clock=call('clock-observe')['virtual_ns'],
                 registers=regs['registers']), (frame['stream'], keys['native']['token']))


def _continue(call, data, layer, point, page):
    screenshot = call('screenshot', name='suspended.png', advance_source_frames=3)
    report = screenshot['screenshot_hooks']
    assert report['ok'] and report['capture_layers'] == []
    assert report['restore'] == dict(ok=True, active=[layer])
    metadata = screenshot['metadata']
    assert metadata['completed_source_raster'] and metadata['application_frame_complete'] is None
    assert metadata['pixel_sha256'] == sha256(_expected_raster(page, (255, 0, 0))).hexdigest()
    if page != 'mode13':
        layout = 'vga-mode12' if page == 'planar' else 'vbe-banked-101'
        assert metadata['scanout_layout'] == metadata['frame']['scanout-layout'] == layout
    assert _edges(call, ('a', True)) == ['a', 'shift']
    _reach(call, point)
    data_hex = call('memory', address=data, length=7, space='physical')['hex']
    assert data_hex == '41424344411e02'
    assert _edges(call, ('a', False), ('shift', False)) == []
    result = call('run', timeout_ms=10000)
    assert result['outcome'] == 'guest_exit' and result['process']['termination']['code'] == 37
    return dict(frame_id=metadata['frame_id'], captured=metadata['captured_ns'],
                pixels=metadata['pixel_sha256'], file_and_key=data_hex, exit_code=37), screenshot['artifact']


@pytest.mark.parametrize('page', ['mode13', 'planar', 'banked'])
def test_fresh_server_restores_source_input_layer_open_file_and_next_stop(tmp_path, record_property, page):
    runtime = _inputs()
    boot = runtime_info(runtime['FDISBULL_FREEDOS_RUNTIME'])
    code = assemble(tmp_path, 'epoch', _program(page), runtime['NASM'])
    assert code[-12:-8] == b'EPO1'
    ready, received, color, buffer = struct.unpack('<4H', code[-8:])
    directory, db = tmp_path / 'input', tmp_path / 'epoch.fdb'
    directory.mkdir()
    binary = directory / 'EPOCH.COM'
    binary.write_bytes(code)
    (directory / 'DATA.BIN').write_bytes(b'ABCD')
    with Project.create(db, binary, image='com') as project:
        project.analyze(max_instructions=128)
        address = hex(project.regions(1)[0].start + color - 0x100)
        layer = project.debug_layer('Mask', kind='ram', patches=[
            dict(address=address, expected_hex='01', data_hex='00')])['layer']
    options = dict(backend='qemu-dos', executable=runtime['qemu'], game_dir=str(directory),
                   freedos_runtime=runtime['FDISBULL_FREEDOS_RUNTIME'], dos_mcopy=runtime['FDISBULL_QEMU_DOS_MCOPY'],
                   qemu_clock='virtual', qemu_retrace='precise', qemu_checkpoint_tool=runtime['FDISBULL_QEMU_IMG'],
                   qemu_transport='pipe', qemu_firmware=runtime['FDISBULL_QEMU_DOS_FIRMWARE'], boot_timeout_ms=60000)
    if page != 'mode13':
        options['qemu_video_source_profile'] = 'vga-640x480'
    record_property('epoch_layout', page)
    retained = []
    with _server(db, tmp_path / 'first.log', retained) as (invoke, _):
        first = invoke('debug-launch', **options)['run']
        call = _live(invoke, first)
        base = int(call('registers')['linear_pc'], 0) - 0x100
        data = hex(base + buffer)
        call('layer-stack', active=[layer])
        _reach(call, call('breakpoint', address=hex(base + ready))['breakpoint_id'])
        # Clear the coalesced boot RTC event before strict source observation.
        time.sleep(1.1)
        call('clock-observe')
        call('video-frame-start')
        assert _edges(call, ('shift', True)) == ['shift']
        hidden = call('screenshot', name='masked.png', advance_source_frames=3)
        _reach(call, call('breakpoint', address=hex(base + ready))['breakpoint_id'])
        point = call('breakpoint', address=hex(base + received))['breakpoint_id']
        call('screenshot-hooks', configuration=dict(require_fresh_frame=False, suspend_layers=[layer]))
        before, owners = _snapshot(call, data, layer, page)
        saved = call('save-anchor-stone', name='epoch.qcow2')
        generation = saved['metadata']['workspace']['generation']['artifact']
        original, image = _continue(call, data, layer, point, page)
        _end(invoke, first)
    preserved = directory.rename(tmp_path / 'preserved')
    with _server(db, tmp_path / 'second.log', retained) as (invoke, request):
        stale = request('debug-status', run=first, project=str(db))
        assert not stale['ok'] and 'Live run not owned' in stale['error']['message']
        assert invoke('debug-state-info', artifact=saved['artifact'])['sha256'] == saved['sha256']
        second = invoke('debug-launch', dos_generation=generation, **options)['run']
        assert second != first
        call = _live(invoke, second)
        loaded = call('load-anchor-stone', artifact=saved['artifact'])
        assert loaded['source_binding_restored'] and loaded['workspace_restored'] and not loaded['host_files_restored']
        rebound = loaded['controls']['breakpoints'][str(point)]
        after, fresh = _snapshot(call, data, layer, page)
        assert before == after
        assert all(old and new and old != new for old, new in zip(owners, fresh))
        replay, restored = _continue(call, data, layer, rebound, page)
        assert original == replay
        _end(invoke, second)
        runs = invoke('debug-runs')['runs']
        assert {row['id'] for row in runs} == {first, second} and all(row['ended'] for row in runs)
    assert retained.count('debug-screenshot') == 3
    with Project(db) as project:
        _pixels(project, hidden['artifact'], (0, 0, 0), page)
        for artifact in (image, restored):
            assert _pixels(project, artifact, (255, 0, 0), page) == original['pixels']
    assert not directory.exists()
    assert {p.name: p.read_bytes() for p in preserved.iterdir()} == {'EPOCH.COM': code, 'DATA.BIN': b'ABCD'}
    assert runtime_info(runtime['FDISBULL_FREEDOS_RUNTIME']) == boot
    record_property('source_sha256', sha256(code).hexdigest())
    record_property('epoch_image_sha256', boot['files']['system.img']['sha256'])
    record_property('epoch_checkpoint_sha256', saved['sha256'])
    record_property('epoch_fresh_owners', len(fresh))
    record_property('epoch_retained_screenshots', retained.count('debug-screenshot'))
    record_property('epoch_continuation', json.dumps(original, sort_keys=True))
