"""Branch a dirty DOS file and directory search, then reopen without the source tree."""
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
from test_qemu_dos_workspace_native import _inputs, _launch, _mz, _open, _runtime_base, _word


def _probe(folder, nasm):
    # The program chooses the branch byte from BIOS keyboard input. It
    # writes the prefix only once, before starting the directory search.
    code = assemble(folder, 'branch-search', r"""
bits 16
org 100h
    push cs
    pop ds
    mov dx, filename
    mov ax, 3d02h
    int 21h
    jc fail
    mov [handle], ax
    mov bx, ax
    mov dx, prefix
    mov cx, 2
    mov ah, 40h
    int 21h
    jc fail
    cmp ax, 2
    jne fail
    mov dx, dta
    mov ah, 1ah
    int 21h
    mov dx, pattern
    xor cx, cx
    mov ah, 4eh
    int 21h
    jc fail
    mov word [phase], 1
ready:
    nop
    xor ax, ax
    int 16h
    mov [choice], al
    mov word [phase], 2
accepted:
    nop
    mov ah, 4fh
    int 21h
    jc fail
    mov bx, [handle]
    mov dx, choice
    mov cx, 1
    mov ah, 40h
    int 21h
    jc fail
    cmp ax, 1
    jne fail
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
handle: dw 0
phase: dw 0
filename: db 'BRANCH.BIN',0
pattern: db '*.BIN',0
prefix: db 'Q:'
choice: db 0
result: times 5 db 0
dta: times 43 db 0
    db 'BR02'
    dw ready-100h,accepted-100h,done-100h,phase-100h,choice-100h,result-100h,dta-100h
""", nasm)
    assert code[-18:-14] == b'BR02'
    return code, dict(zip(('ready', 'accepted', 'done', 'phase', 'choice', 'result', 'dta'),
                          struct.unpack_from('<7H', code, len(code) - 14), strict=True))


def _bytes(debug, where, size):
    data = bytes.fromhex(debug.memory(where, length=size, space='physical')['hex'])
    assert len(data) == size
    return data


def _park(debug, address):
    point = debug.breakpoint(address)['breakpoint_id']
    try:
        result = debug.run(timeout_ms=15000)
        assert result['outcome'] == 'breakpoint', result['outcome']
        assert point in result['session']['stop_reason']['breakpoint_ids']
        assert int(debug.registers()['linear_pc'], 0) == address
    finally:
        debug.delete_breakpoint(point)


def _open_boundary(debug, addresses):
    assert _word(debug, addresses['phase']) == 1
    handle, = [h for h in _open(debug)['handles'] if h['dos_name'] == 'BRANCH.BIN']
    assert (handle['access'], handle['position']) == ('read-write', 2)
    raw = _bytes(debug, addresses['dta'], 43)
    assert _bytes(debug, addresses['choice'], 1) == b'\0'
    assert not debug.input_state()['leases'] and not debug.input_state()['pending_edges']
    return raw


def _completed(debug, addresses, choice, initial):
    assert _word(debug, addresses['phase']) == 3
    assert not [h for h in _open(debug)['handles'] if h['dos_name'] == 'BRANCH.BIN']
    assert not debug.input_state()['leases'] and not debug.input_state()['pending_edges']
    assert _bytes(debug, addresses['result'], 5) == b'Q:' + choice.encode() + b'D\0'
    following = _bytes(debug, addresses['dta'], 43)
    names = [raw[30:].split(b'\0')[0].upper() for raw in (initial, following)]
    assert set(names) == {b'BRANCH.BIN', b'OTHER.BIN'}
    return following


def _finish(debug, addresses, choice, initial):
    assert _open_boundary(debug, addresses) == initial
    lease = debug.keyboard_key_down(choice)['lease']
    _park(debug, addresses['accepted'])
    assert _word(debug, addresses['phase']) == 2
    assert _bytes(debug, addresses['choice'], 1) == choice.encode()
    debug.keyboard_key_up(lease)
    _park(debug, addresses['done'])
    return _completed(debug, addresses, choice, initial)


def _restore(debug, history, node, expected):
    before = debug.vm.process
    previous = debug.dos_process_info()['capture_epoch']
    replay = debug.rewind(history=history, node=node, timeout_ms=60000)
    assert before.poll() == 0 and before is not debug.vm.process
    assert debug.dos_process_info()['capture_epoch'] != previous
    assert replay['restore']['source_binding_restored'] and replay['cursor'] == node
    assert replay['valid'] and replay['target_checkpoint']['sha256'] == expected
    assert replay['host_files_restored'] is False
    return replay


def _exit(debug):
    done = debug.run(timeout_ms=10000)
    assert done['outcome'] == 'guest_exit' and done['process']['termination']['code'] == 42


def _cold(control):
    directory = Path(control['directory'])
    assert not directory.exists()
    runtime = _inputs()
    first = bytes.fromhex(control['first'])
    following = bytes.fromhex(control['following'])
    branches = control['nodes']
    addresses = control['addresses']
    with Project(control['database']) as project:
        with _launch(project, runtime, directory, generation=control['generation']) as debug:
            assert debug.workspace_read('BRANCH.BIN')['data'] == b'Q:bD'
            head = control['history']
            assert not debug.rewind_status(history=head)['valid']
            for choice in ('a', 'b'):
                item = branches[choice]
                reached = _restore(debug, head, item['id'], item['sha256'])
                head = reached['history']
                assert _completed(debug, addresses, choice, first) == following
                assert debug.workspace_read('BRANCH.BIN')['data'] == b'Q:' + choice.encode() + b'D'
                assert debug.workspace_read('OTHER.BIN')['data'] == b'unchanged'
            root = branches['root']
            _restore(debug, head, root['id'], root['sha256'])
            assert _open_boundary(debug, addresses) == first
            assert _finish(debug, addresses, 'c', first) == following
            latest = debug.rewind_record(advance='capture', timeout_ms=60000)
            assert latest['captures_used'] == 4
            assert latest['nodes'][-1]['parent'] == root['id']
            assert set(latest['node_ids']) == {row['id'] for row in branches.values()} | {latest['cursor']}
            assert latest['state_bytes_used'] == sum(row['checkpoint']['size'] for row in latest['nodes'])
            assert debug.workspace_read('BRANCH.BIN')['data'] == b'Q:cD'
            assert not directory.exists()
            owner = debug.vm.process
            _exit(debug)
        assert owner.poll() == 0
        for item in branches.values():
            assert project.debug_state_info(item['artifact'])['sha256'] == item['sha256']
    return dict(pid=os.getpid(), state_bytes=latest['state_bytes_used'],
                checkpoints=[node['checkpoint']['sha256'] for node in latest['nodes']])


@pytest.mark.parametrize('image', ['com', 'mz'])
def test_cold_workspace_history_keeps_open_file_and_search_per_branch(tmp_path, image, record_property):
    runtime = _inputs()
    folder = tmp_path / 'build'
    folder.mkdir()
    code, offsets = _probe(folder, runtime['NASM'])
    directory = tmp_path / 'original'
    directory.mkdir()
    source = directory / ('BRANCH.COM' if image == 'com' else 'BRANCH.EXE')
    source.write_bytes(code if image == 'com' else _mz(code))
    (directory / 'BRANCH.BIN').write_bytes(b'ABCD')
    (directory / 'OTHER.BIN').write_bytes(b'unchanged')
    original = {p.name: digest(p) for p in directory.iterdir()}
    database = tmp_path / 'branches.fdb'
    with Project.create(database, source, image=image) as project:
        with _launch(project, runtime, directory) as debug:
            base = _runtime_base(debug)
            addresses = {key: base + offset for key, offset in offsets.items()}
            _park(debug, addresses['ready'])
            first = _open_boundary(debug, addresses)
            started = debug.rewind_start(max_steps=4, max_bytes=128 * 1024 * 1024, timeout_ms=60000)
            root = started['cursor']
            observed = debug.workspace_status(include_guest_files=True)['guest_files']
            cursor, = [row for row in observed['cursors'] if row['dos_name'] == 'BRANCH.BIN']
            assert cursor['position'] == 2 and len(cursor['handles']) == 1
            live = debug.rewind_status()
            assert live['valid'] and live['cursor'] == root and live['captures_used'] == 1
            parent = dict(id=root, **started['nodes'][0]['checkpoint'])
            assert started['valid'] and not started['host_files_restored']
            nodes = {'root': parent}
            sealed = {}
            for choice in ('a', 'b'):
                if choice == 'b':
                    _restore(debug, recorded['history'], root, parent['sha256'])
                result = _finish(debug, addresses, choice, first)
                if choice == 'a':
                    following = result
                assert result == following
                status = debug.rewind_status()
                assert not status['valid'] and status['cursor'] is None
                recorded = debug.rewind_record(advance='capture', timeout_ms=60000)
                latest = recorded['nodes'][-1]
                assert latest['parent'] == root and latest['edge']['kind'] == 'capture'
                nodes[choice] = dict(id=recorded['cursor'], **latest['checkpoint'])
                assert debug.workspace_read('BRANCH.BIN')['data'] == b'Q:' + choice.encode() + b'D'
                sealed[choice] = debug.workspace_status()['generation']['artifact']
            assert len(set(sealed.values())) == 2
            assert debug.workspace_read('BRANCH.BIN', sealed['a'])['data'] == b'Q:aD'
            assert debug.workspace_read('BRANCH.BIN', sealed['b'])['data'] == b'Q:bD'
            assert len(set(row['sha256'] for row in nodes.values())) == 3
            owner = debug.vm.process
            _exit(debug)
        assert owner.poll() == 0
    # Only the disposable, authored test input is moved. Prove that the new
    # process uses the persisted workspace instead of reopening a host file.
    preserved = tmp_path / 'preserved'
    directory.rename(preserved)
    # A fresh import with the same executable, DOS path and runtime is
    # still a different workspace. Refuse before replacing that owner.
    unrelated = tmp_path / 'other-workspace'
    unrelated.mkdir()
    (unrelated / source.name).write_bytes((preserved / source.name).read_bytes())
    (unrelated / 'BRANCH.BIN').write_bytes(b'Z999')
    (unrelated / 'OTHER.BIN').write_bytes(b'unchanged')
    with Project(database) as project:
        with _launch(project, runtime, unrelated) as debug:
            owner = debug.vm.process
            current = debug.workspace_status()['generation']['artifact']
            before = debug.registers()
            with pytest.raises(ValueError, match='History source, version, runtime or target identity differs'):
                debug.rewind(history=recorded['history'], node=root, timeout_ms=60000)
            assert debug.vm.process is owner and owner.poll() is None
            assert debug.registers() == before
            assert debug.workspace_status()['generation']['artifact'] == current
            assert debug.workspace_read('BRANCH.BIN')['data'] == b'Z999'
        assert owner.poll() == 0
    assert (unrelated / 'BRANCH.BIN').read_bytes() == b'Z999'
    cold = receive(__file__, dict(database=str(database), directory=str(directory), generation=sealed['b'],
        history=recorded['history'], nodes=nodes, addresses=addresses, first=first.hex(), following=following.hex()))
    assert not directory.exists()
    assert {p.name: digest(p) for p in preserved.iterdir()} == original
    assert len(set(cold['checkpoints'])) == 4
    assert cold['checkpoints'][:3] == [nodes[key]['sha256'] for key in ('root', 'a', 'b')]
    assert 0 < cold['state_bytes'] <= 128 * 1024 * 1024
    record_property('source_sha256', original[source.name])
    record_property('qemu_sha256', digest(runtime['qemu']))
    record_property('checkpoint_digests', ','.join(cold['checkpoints']))
    record_property('directory_search_sha256', sha256(first + following).hexdigest())
    record_property('history_state_bytes', cold['state_bytes'])
    record_property('host_tree_unchanged', 'yes')
    record_property('other_workspace_refused', 'yes')
    record_property('cold_restored_branches', 2)
    record_property('cold_new_branches', 1)


if __name__ == '__main__':
    print(json.dumps(_cold(json.load(sys.stdin))))
