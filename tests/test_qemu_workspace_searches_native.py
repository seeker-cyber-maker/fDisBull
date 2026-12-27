"""Restore two DOS searches, a changed directory and one open relative file."""
from hashlib import sha256
import json
import os
from pathlib import Path
import struct
import sys

import pytest

from fdisbull.project import Project
from support.dos_guest_receiver import receive
from support.dos_process_fixture import assemble, digest
from test_qemu_dos_workspace_native import _inputs, _launch, _mz, _runtime_base, _word
from test_qemu_workspace_history_native import _bytes, _exit, _park


def _program(build, nasm):
    # The two FindFirst calls use the same relative mask in different
    # directories. Each search retains its own DOS disk transfer area.
    code = assemble(build, 'two-searches', r"""
bits 16
org 100h
    push cs
    pop ds
    mov dx, left_dir
    mov ah, 3bh
    int 21h
    jc failed
    call open_slot
    mov [handle], bx
    mov dx, observed
    mov cx, 1
    call read_exact
    mov dx, left_dta
    call first
    mov dx, right_dir
    mov ah, 3bh
    int 21h
    jc failed
    mov dx, right_dta
    call first
ready:
    nop
    mov ah, 2fh
    int 21h
    mov [active], bx
    mov [active+2], es
    ; Resume the active right search first, without reselecting its DTA.
    mov ah, 4fh
    int 21h
    jc failed
    mov dx, left_dta
    mov ah, 1ah
    int 21h
    mov ah, 4fh
    int 21h
    jc failed
second:
    nop
    mov ah, 4fh
    int 21h
    jnc failed
    mov [errors], ax
    mov dx, right_dta
    mov ah, 1ah
    int 21h
    mov ah, 4fh
    int 21h
    jnc failed
    mov [errors+2], ax
    xor dx, dx
    mov si, cwd
    mov ah, 47h
    int 21h
    jc failed
    ; The existing handle still reads LEFT. The new relative open uses RIGHT.
    mov bx, [handle]
    mov dx, observed+1
    mov cx, 1
    call read_exact
    call close_slot
    call open_slot
    mov dx, observed+2
    mov cx, 2
    call read_exact
    call close_slot
done:
    nop
    mov ax, 4c2ah
    int 21h
failed:
    mov ax, 4c7fh
    int 21h
first:
    mov ah, 1ah
    int 21h
    xor cx, cx
    mov dx, pattern
    mov ah, 4eh
    int 21h
    jc failed
    ret
open_slot:
    mov dx, filename
    mov ax, 3d00h
    int 21h
    jc failed
    mov bx, ax
    ret
read_exact:
    mov ah, 3fh
    int 21h
    jc failed
    cmp ax, cx
    jne failed
    ret
close_slot:
    mov ah, 3eh
    int 21h
    jc failed
    ret
left_dir:  db 'LEFT', 0
right_dir: db '..\RIGHT', 0
filename:  db 'SLOT.DAT', 0
pattern:   db '*.IDX', 0
left_dta:  times 43 db 0
right_dta: times 43 db 0
handle:    dw 0
active:    dw 0, 0
errors:    dw 0, 0
observed:  times 4 db 0
cwd:       times 64 db 0
    db 'DT02'
    dw ready-100h, second-100h, done-100h, left_dta-100h, right_dta-100h
    dw handle-100h, active-100h, errors-100h, observed-100h, cwd-100h
""", nasm)
    assert code[-24:-20] == b'DT02'
    names = ('ready', 'second', 'done', 'left_dta', 'right_dta', 'handle', 'active', 'errors', 'observed', 'cwd')
    return code, dict(zip(names, struct.unpack('<10H', code[-20:]), strict=True))


def _inputs_tree(directory, image, com):
    directory.mkdir()
    program = directory / ('SEARCH.COM' if image == 'com' else 'SEARCH.EXE')
    program.write_bytes(com if image == 'com' else _mz(com))
    for name, data in (('LEFT', b'LA'), ('RIGHT', b'RB')):
        folder = directory / name
        folder.mkdir()
        (folder / 'SLOT.DAT').write_bytes(data)
        for i in ('1', '2'):
            (folder / (name[0] + i + '.IDX')).write_bytes(data)
    return program


def _tree(root):
    return {str(p.relative_to(root)): digest(p) for p in root.rglob('*') if p.is_file()}


def _searches(debug, addresses):
    return [_bytes(debug, addresses[key], 43) for key in ('left_dta', 'right_dta')]


def _boundary(debug, addresses):
    assert _runtime_base(debug) == addresses['ready']
    status = debug.workspace_status(include_guest_files=True)
    files = status['guest_files']
    assert files['capture_epoch'] == debug.dos_process_info()['capture_epoch']
    cursor, = [c for c in files['cursors'] if c['dos_name'] == 'SLOT.DAT']
    assert cursor['handles'] == [_word(debug, addresses['handle'])]
    assert (cursor['access'], cursor['position'], cursor['size'], cursor['path']) == ('read', 1, 2, None)
    assert _bytes(debug, addresses['observed'], 4) == b'L\0\0\0'
    return dict(cursor=cursor, first=[data.hex() for data in _searches(debug, addresses)])


def _finish(debug, addresses, before):
    _park(debug, addresses['second'])
    offset, segment = struct.unpack('<HH', _bytes(debug, addresses['active'], 4))
    active_right = segment * 16 + offset == addresses['right_dta']
    assert active_right
    second = _searches(debug, addresses)
    for prefix, first, following in zip((b'L', b'R'), before['first'], second, strict=True):
        # FAT enumeration order is incidental. Both names must be distinct
        # members of this directory, and the cold order must match the baseline.
        names = {raw[30:].split(b'\0', 1)[0] for raw in (bytes.fromhex(first), following)}
        assert names == {prefix + b'1.IDX', prefix + b'2.IDX'}
    _park(debug, addresses['done'])
    errors = struct.unpack('<HH', _bytes(debug, addresses['errors'], 4))
    cwd = _bytes(debug, addresses['cwd'], 64).split(b'\0', 1)[0]
    observed = _bytes(debug, addresses['observed'], 4)
    assert errors == (0x12, 0x12) and cwd == b'RIGHT' and observed == b'LARB'
    files = debug.workspace_status(include_guest_files=True)['guest_files']
    assert not [c for c in files['cursors'] if c['dos_name'] == 'SLOT.DAT']
    _exit(debug)
    return dict(search_continuation_sha256=sha256(b''.join(second)).hexdigest(),
                guest_readback_sha256=sha256(observed).hexdigest(), exhausted_searches=errors.count(0x12),
                active_right_dta=int(active_right), right_cwd=int(cwd == b'RIGHT'), guest_exit=42)


def _cold(control):
    directory = Path(control['directory'])
    assert not directory.exists()
    with Project(control['database']) as project:
        info = project.debug_state_info(control['checkpoint'])
        assert info['sha256'] == control['sha256']
        workspace = info['metadata']['workspace']
        assert workspace['source_sha256'] == project.meta['source_sha256'] == control['source']
        with _launch(project, _inputs(), directory, generation=control['child']) as debug:
            assert debug.workspace_read(r'RIGHT\SLOT.DAT')['data'] == b'ZZ'
            old = debug.vm.process
            epoch = debug.dos_process_info()['capture_epoch']
            result = debug.load_state(control['checkpoint'], timeout_ms=60000)
            owner = debug.vm.process
            assert owner is not old and old.poll() == 0
            assert result['capture_epoch'] != epoch and result['sha256'] == info['sha256']
            assert result['source_binding_restored'] and result['workspace_restored']
            assert result['workspace'] == workspace and not result['host_files_restored']
            current = debug.workspace_status()
            assert current['generation'] == workspace['generation']
            assert current['base_generation'] == workspace['base_generation']
            assert debug.workspace_read(current['source_dospath'])['sha256'] == control['source']
            assert debug.workspace_read(r'RIGHT\SLOT.DAT')['data'] == b'RB'
            assert debug.workspace_read(r'RIGHT\SLOT.DAT', control['child'])['data'] == b'ZZ'
            before = _boundary(debug, control['addresses'])
            assert before == control['before']
            following = _finish(debug, control['addresses'], before)
        assert owner.poll() == 0
    assert not directory.exists()
    return dict(pid=os.getpid(), following=following)


@pytest.mark.parametrize('image', ['com', 'mz'])
def test_cold_two_directory_searches_and_relative_reopen(tmp_path, image, record_property):
    runtime = _inputs()
    build = tmp_path / 'build'
    build.mkdir()
    com, offsets = _program(build, runtime['NASM'])
    directory = tmp_path / 'input'
    program = _inputs_tree(directory, image, com)
    original = _tree(directory)
    source = original[program.name]
    database = tmp_path / 'searches.fdb'
    with Project.create(database, program, image=image) as project:
        with _launch(project, runtime, directory) as debug:
            owner = debug.vm.process
            base = _runtime_base(debug)
            addresses = {key: base + offset for key, offset in offsets.items()}
            _park(debug, addresses['ready'])
            before = _boundary(debug, addresses)
            saved = debug.save_state(name='searches.qcow2')
            workspace = saved['metadata']['workspace']
            assert workspace['source_sha256'] == source and workspace['source_dospath'] == program.name
            generation = workspace['generation']['artifact']
            staged = debug.workspace_edit(generation, 'write', path=r'RIGHT\SLOT.DAT', data=b'ZZ',
                                          expected_sha256=original['RIGHT/SLOT.DAT'])
            assert not staged['active'] and staged['parent_generation'] == generation
            child = staged['generation']['artifact']
            assert child != generation and debug.workspace_status()['generation'] == workspace['generation']
            assert _boundary(debug, addresses) == before
            baseline = _finish(debug, addresses, before)
        assert owner.poll() == 0
    preserved = tmp_path / 'preserved'
    directory.rename(preserved)
    cold = receive(__file__, dict(database=str(database), directory=str(directory), source=source,
        checkpoint=saved['artifact'], sha256=saved['sha256'], child=child, addresses=addresses, before=before))
    assert cold['following'] == baseline
    assert not directory.exists() and _tree(preserved) == original
    record_property('program_sha256', source)
    record_property('qemu_sha256', digest(runtime['qemu']))
    record_property('checkpoint_sha256', saved['sha256'])
    record_property('staged_generation_sha256', staged['generation']['sha256'])
    record_property('inputs_sha256', sha256(json.dumps(original, sort_keys=True, separators=(',', ':')).encode()).hexdigest())
    for key, value in baseline.items():
        record_property(key, value)


if __name__ == '__main__':
    print(json.dumps(_cold(json.load(sys.stdin))))
