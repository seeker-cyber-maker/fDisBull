"""Reopen a DOS timeline with a private disk and correlate pixels with guest file I/O."""
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import sys

from PIL import Image
import pytest

from fdisbull.project import Project
from support.dos_guest_receiver import receive
from support.dos_process_fixture import assemble, digest
from test_qemu_dos_workspace_native import _inputs, _mz, _runtime_base, _word
from test_qemu_workspace_history_native import _bytes, _exit, _park


def _fixture(build, nasm):
    # The guest writes one prefix before the branch. A BIOS key selects
    # the red intensity. A final Z requests a close and readback.
    data = assemble(build, 'color-file', r"""
bits 16
org 100h
    push cs
    pop ds
    mov ax, 13h
    int 10h
    mov dx, 3c8h
    xor al, al
    out dx, al
    inc dx
    xor bx, bx
palette:
    mov al, bl
    and al, 63
    out dx, al
    xor al, al
    out dx, al
    out dx, al
    inc bl
    jnz palette
    mov dx, filename
    mov ax, 3d02h
    int 21h
    jc fail
    mov [handle], ax
    mov bx, ax
    mov ah, 40h
    mov cx, 2
    mov dx, prefix
    int 21h
    jc fail
    cmp ax, 2
    jne fail
    mov al, 8
    call paint
    mov word [phase], 1
ready:
    nop
    xor ax, ax
    int 16h
    mov [choice], al
    mov bx, [handle]
    mov dx, choice
    mov cx, 1
    mov ah, 40h
    int 21h
    jc fail
    cmp ax, 1
    jne fail
    mov al, [choice]
    and al, 3
    shl al, 4
    call paint
    mov word [phase], 2
    xor ax, ax
    int 16h
    cmp al, 'z'
    jne fail
    mov bx, [handle]
    mov ah, 3eh
    int 21h
    jc fail
    mov ah, 0dh
    int 21h
    mov dx, filename
    mov ax, 3d00h
    int 21h
    jc fail
    mov bx, ax
    mov dx, result
    mov cx, 5
    mov ah, 3fh
    int 21h
    jc fail
    cmp ax, 4
    jne fail
    mov ah, 3eh
    int 21h
    jc fail
    mov word [phase], 3
done:
    nop
    mov ax, 4c2ah
    int 21h
fail:
    mov ax, 4c7fh
    int 21h
paint:
    mov bx, 0a000h
    mov es, bx
    mov ah, al
    xor di, di
    mov cx, 32000
    cld
    rep stosw
    ret
filename: db 'COLOR.DAT',0
handle: dw 0
phase: dw 0
prefix: db 'Q:'
choice: db 0
result: times 5 db 0
    db 'CLR1'
    dw ready-100h, phase-100h, choice-100h, done-100h, result-100h
""", nasm)
    assert data[-14:-10] == b'CLR1'
    return data, dict(zip(('ready','phase','choice','done','result'),
                          struct.unpack_from('<5H', data, len(data)-10), strict=True))


def _start(project, runtime, directory, kind, generation=None):
    return project.debugger(runtime['qemu'], directory, backend='qemu-dos',
        freedos_runtime=runtime['FDISBULL_FREEDOS_RUNTIME'], dos_generation=generation,
        dos_mcopy=runtime['FDISBULL_QEMU_DOS_MCOPY'], qemu_transport='pipe',
        qemu_firmware=runtime['FDISBULL_QEMU_DOS_FIRMWARE'],
        qemu_checkpoint_tool=runtime['FDISBULL_QEMU_IMG'], qemu_clock='virtual',
        boot_timeout_ms=60000, **({'qemu_retrace': 'precise'} if kind == 'source-raster' else {}))


def _position(debug, addresses, choice=None):
    assert _word(debug, addresses['phase']) == (2 if choice else 1)
    assert _bytes(debug, addresses['choice'], 1) == (choice.encode() if choice else b'\0')
    current = debug.workspace_status(include_guest_files=True)['guest_files']
    file, = [r for r in current['cursors'] if r['dos_name'] == 'COLOR.DAT']
    assert file['access'] == 'read-write' and file['position'] == (3 if choice else 2)
    assert current['capture_epoch'] == debug.dos_process_info()['capture_epoch']
    assert not debug.keyboard_state()['keyboard']['frame_keys']


def _snapshot(debug, addresses, choice):
    _position(debug, addresses, choice)
    summary = debug.timeline_status()
    assert summary['valid'] and not summary['current_dirty']
    receipt = debug.timeline_image(point=summary['point'])
    row = debug.project.db.execute('SELECT data FROM debug_artifacts WHERE id=?',
                                   (receipt['artifact'],)).fetchone()
    raw = bytes(row['data'])
    assert hashlib.sha256(raw).hexdigest() == receipt['sha256']
    value = (ord(choice) & 3) << 4
    assert _bytes(debug, 0xa0000, 64000) == bytes([value]) * 64000
    with Image.open(io.BytesIO(raw)) as image:
        assert image.width % 320 == image.height % 200 == 0
        pixels = image.convert('RGB').tobytes()
        # The published renderer uses VGA c6_to_8. The source raster
        # repeats the high two DAC bits instead. Check each codec exactly.
        extra = value >> 4 if summary.get('frame_source') == 'source-raster' else (value & 1) * 3
        red = (value << 2) | extra
        assert pixels == bytes([red, 0, 0]) * (image.width * image.height)
    return dict(image=receipt['sha256'], pixels=hashlib.sha256(pixels).hexdigest(),
                point=summary['point'], clock=debug.clock_observe()['virtual_ns'],
                cpu=debug.registers()['registers'])


def _paint(debug, addresses, choice):
    _position(debug, addresses)
    result = debug.timeline_advance(frames=3, inputs=[
        dict(frame=0, edges=[dict(key=choice, pressed=True)]),
        dict(frame=1, edges=[dict(key=choice, pressed=False)])], timeout_ms=60000)
    assert result['completed_frames'] == 3 and result['completed_guest_frame'] is None
    return _snapshot(debug, addresses, choice)


def _close(debug, addresses, choice, *, timeline=True):
    if timeline:
        assert debug.timeline_stop()['stopped']
    debug.frame_inputs([dict(key='z', pressed=True)])
    _park(debug, addresses['done'])
    debug.frame_inputs([dict(key='z', pressed=False)])
    assert not debug.keyboard_state()['keyboard']['frame_keys']
    assert _word(debug, addresses['phase']) == 3
    expected = b'Q:' + choice.encode() + b'D'
    assert _bytes(debug, addresses['result'], 5) == expected + b'\0'
    debug.workspace_seal(timeout_ms=60000)
    assert debug.workspace_read('COLOR.DAT')['data'] == expected
    selected = debug.workspace_status()['generation']['artifact']
    _exit(debug)
    return selected


def _cold(control):
    directory = Path(control['directory'])
    assert not directory.exists()
    addresses = control['addresses']
    kind = control['kind']
    with Project(control['database']) as project:
        with _start(project, _inputs(), directory, kind, control['generation']) as debug:
            assert debug.workspace_read('COLOR.DAT')['data'] == b'Q:aD'
            before = debug.vm.process
            epoch = debug.dos_process_info()['capture_epoch']
            head = control['first']
            inspected = debug.timeline_status(timeline=control['timeline'])
            assert not inspected['valid'] and inspected['point'] is None
            assert debug.vm.process is before and before.poll() is None
            resume = debug.timeline_rewind(timeline=control['timeline'], point=head['point'])
            assert resume['valid'] and before.poll() == 0
            assert debug.dos_process_info()['capture_epoch'] != epoch
            assert _snapshot(debug, addresses, 'a') == head
            assert debug.workspace_read('COLOR.DAT')['data'] == b'ABCD'
            pinned = debug.timeline_pin('color-a.qcow2')
            saved_point, = [row for row in resume['nodes'] if row['id'] == head['point']]
            assert pinned['sha256'] == saved_point['checkpoint']['sha256']
            assert project.debug_state_info(pinned['artifact'])['sha256'] == pinned['sha256']
            first_owner = debug.vm.process
            parent = debug.timeline_rewind(point=control['root'])
            assert parent['valid'] and first_owner.poll() == 0
            branch = _paint(debug, addresses, 'b')
            assert branch['pixels'] != head['pixels']
            status = debug.timeline_status()
            nodes = {node['id']: node for node in status['nodes']}
            assert len(nodes) == 7
            for last in (head, branch):
                cursor = last['point']
                for _ in range(3):
                    cursor = nodes[cursor]['parent']
                assert cursor == control['root']
            if control['storage'] == 'delta':
                assert status['delta_state_points'] >= 1
                assert status['retained_encoded_state_payload_bytes'] < status['reconstructed_state_payload_bytes']
            else:
                assert status['full_state_points'] == 7
            owner = debug.vm.process
            final = _close(debug, addresses, 'b')
        assert owner.poll() == 0

        # Pinned deltas must load as ordinary full checkpoints on a fresh
        # machine. Restoring A cannot overwrite B's sealed file.
        with _start(project, _inputs(), directory, kind, final) as debug:
            assert debug.workspace_read('COLOR.DAT')['data'] == b'Q:bD'
            previous = debug.vm.process
            restored = debug.load_state(pinned['artifact'])
            assert restored['workspace_restored'] and previous.poll() == 0
            assert debug.clock_observe()['virtual_ns'] == head['clock']
            assert debug.registers()['registers'] == head['cpu']
            _position(debug, addresses, 'a')
            assert _bytes(debug, 0xa0000, 64000) == bytes([16]) * 64000
            assert debug.workspace_read('COLOR.DAT', final)['data'] == b'Q:bD'
            owner = debug.vm.process
            _close(debug, addresses, 'a', timeline=False)
        assert owner.poll() == 0
    assert not directory.exists()
    return dict(pid=os.getpid(), generation=final, branch=branch, pinned_sha256=pinned['sha256'],
                delta_count=status['delta_state_points'], points=len(nodes))


@pytest.mark.parametrize(('kind', 'storage', 'image'), [
    ('renderer', 'full', 'com'), ('renderer', 'delta', 'mz'),
    ('source-raster', 'full', 'mz'), ('source-raster', 'delta', 'com')])
def test_cold_workspace_frame_branch_and_cursor(tmp_path, kind, storage, image, record_property):
    runtime = _inputs()
    build = tmp_path / 'build'
    build.mkdir()
    code, offsets = _fixture(build, runtime['NASM'])
    directory = tmp_path / 'input'
    directory.mkdir()
    source = directory / ('COLOR.COM' if image == 'com' else 'COLOR.EXE')
    source.write_bytes(code if image == 'com' else _mz(code))
    (directory / 'COLOR.DAT').write_bytes(b'ABCD')
    original = {p.name: digest(p) for p in directory.iterdir()}
    database = tmp_path / 'color.fdb'
    with Project.create(database, source, image=image) as project:
        with _start(project, runtime, directory, kind) as debug:
            base = _runtime_base(debug)
            addresses = {k: base + v for k, v in offsets.items()}
            _park(debug, addresses['ready'])
            if kind == 'source-raster':
                debug.video_frame_start()
                assert debug.video_frame_advance(timeout_ms=15000)['advance_completed']
            start = debug.timeline_start(frame_source=kind, storage_mode=storage, max_frames=8)
            root = start['point']
            assert root and start['valid']
            first = _paint(debug, addresses, 'a')
            history = debug.timeline_status()['timeline']
            owner = debug.vm.process
            saved = _close(debug, addresses, 'a')
        assert owner.poll() == 0
    prior = tmp_path / 'preserved'
    directory.rename(prior)
    other = tmp_path / 'unrelated'
    other.mkdir()
    (other / source.name).write_bytes((prior / source.name).read_bytes())
    (other / 'COLOR.DAT').write_bytes(b'Q:aD')
    with Project(database) as project:
        with _start(project, runtime, other, kind) as debug:
            before = debug.registers()
            owner = debug.vm.process
            epoch = debug.dos_process_info()['capture_epoch']
            for method in (debug.timeline_start, debug.timeline_rewind, debug.timeline_image):
                with pytest.raises(ValueError, match='runtime or target identity differs'):
                    method(timeline=history)
                assert debug.vm.process is owner and owner.poll() is None
                assert debug.registers() == before and debug.dos_process_info()['capture_epoch'] == epoch
                assert debug.workspace_read('COLOR.DAT')['data'] == b'Q:aD'
        assert owner.poll() == 0
    assert (other / 'COLOR.DAT').read_bytes() == b'Q:aD'
    result = receive(__file__, dict(directory=str(directory), database=str(database), kind=kind,
        storage=storage, root=root, generation=saved, timeline=history, first=first, addresses=addresses))
    assert result['generation'] != saved
    assert {p.name: digest(p) for p in prior.iterdir()} == original and not directory.exists()
    record_property('program_sha256', original[source.name])
    record_property('qemu_sha256', digest(runtime['qemu']))
    record_property('first_pixel_sha256', first['pixels'])
    record_property('second_pixel_sha256', result['branch']['pixels'])
    record_property('first_image_sha256', first['image'])
    record_property('second_image_sha256', result['branch']['image'])
    record_property('first_clock_ns', first['clock'])
    record_property('pinned_state_sha256', result['pinned_sha256'])
    record_property('independent_workspace_refusals', 3)
    record_property('final_guest_files', 'Q:aD,Q:bD,Q:aD')
    record_property('point_count', result['points'])
    record_property('delta_count', result['delta_count'])


if __name__ == '__main__':
    print(json.dumps(_cold(json.load(sys.stdin))))
