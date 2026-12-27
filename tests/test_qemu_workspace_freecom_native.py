"""Two FreeCOM COPY operations separated by a cold FreeDOS workspace restore.

The selected parent is authored. Its child is the runtime's original shell.
This checks copied configuration bytes, without attributing a guest save proof.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
import struct
import sys

import pytest

from fdisbull.freedos_runtime import _member, resolve_runtime
from fdisbull.project import Project
from support.dos_guest_receiver import receive
from support.dos_process_fixture import assemble, digest
from test_qemu_dos_workspace_native import _inputs, _launch, _runtime_base, _word
from test_qemu_dosbox_keyboard_parity_native import _park as reference_park
from test_qemu_dosbox_parity_native import _exit_code
from test_qemu_workspace_history_native import _park


_CONFIG = b'[display]\r\nmode=text\r\n' + b'; configuration line\r\n' * 32 + b'columns=80\r\n'


def _shell():
    root = Path(resolve_runtime()['root'])
    return _member((root / 'source/freecom.zip').read_bytes(), 'BIN/COMMAND.COM', 200_000)


def _parent(directory, nasm):
    # Use an explicit relative executable path rather than the boot shell or
    # COMSPEC. Reclaim the parent's unused allocation before either EXEC.
    code = assemble(directory, 'freecom-parent', r"""
bits 16
org 100h
    nop
    push cs
    pop ds
    push cs
    pop es
    mov sp,800h
    mov bx,90h
    mov ah,4ah
    int 21h
    jc failed
    mov ax,cs
    mov [params+4],ax
    mov [params+8],ax
    mov [params+12],ax
    mov word [params+2],save_tail
    call invoke
    mov [saved],ax
    or ax,ax
    jnz failed
between:
    nop
    mov word [params+2],reload_tail
    call invoke
    mov [reloaded],ax
    or ax,ax
    jnz failed
done:
    nop
    mov ax,4c2ah
    int 21h
failed:
    mov ax,4c7fh
    int 21h
invoke:
    push cs
    pop es
    mov bx,params
    mov dx,shell
    mov ax,4b00h
    int 21h
    jc failed
    push cs
    pop ds
    mov ah,4dh
    int 21h
    push ax
    mov ah,0dh
    int 21h
    pop ax
    ret
params: dw 0,0,0,5ch,0,6ch,0
shell: db '.\COMMAND.COM',0
save_tail: db save_end-save_tail-1,' /C COPY /B INPUT.CFG SLOT.CFG'
save_end: db 13
reload_tail: db reload_end-reload_tail-1,' /C COPY /B SLOT.CFG RELOAD.CFG'
reload_end: db 13
saved: dw 0ffffh
reloaded: dw 0ffffh
    dw between-100h,done-100h,saved-100h,reloaded-100h
""", nasm)
    return code, dict(zip(('between', 'done', 'saved', 'reloaded'), struct.unpack_from('<4H', code, len(code)-8)))


def _inventory(folder):
    return {p.name: digest(p) for p in folder.iterdir()}


def _snapshot(debug, inputs, *, finished):
    for name, pin in inputs.items():
        assert sha256(debug.workspace_read(name)['data']).hexdigest() == pin
    names = {row['dos_path'] for row in debug.workspace_files()['entries']}
    assert ('RELOAD.CFG' in names) is finished
    saved = debug.workspace_read('SLOT.CFG')['data']
    assert saved == _CONFIG
    if finished:
        reloaded = debug.workspace_read('RELOAD.CFG')['data']
        assert reloaded == saved
        return dict(saved_sha256=sha256(saved).hexdigest(), reloaded_sha256=sha256(reloaded).hexdigest())


def _cold(control):
    runtime = _inputs()
    folder = Path(control['folder'])
    addresses = control['addresses']
    assert not folder.exists()
    assert digest(runtime['qemu']) == control['emulator']
    assert sha256(_shell()).hexdigest() == control['inputs']['COMMAND.COM']
    with Project(control['database']) as project:
        assert project.debug_state_info(control['checkpoint'])['sha256'] == control['checkpoint_sha256']
        with _launch(project, runtime, folder, generation=control['generation']) as debug:
            replacement = debug.vm.process
            restored = debug.load_state(control['checkpoint'], timeout_ms=60000)
            assert replacement.poll() == 0 and restored['workspace_restored'] and restored['source_binding_restored']
            owner = debug.vm.process
            assert owner is not replacement
            assert _runtime_base(debug) == addresses['between']
            assert _word(debug, addresses['saved']) == 0 and _word(debug, addresses['reloaded']) == 0xffff
            _snapshot(debug, control['inputs'], finished=False)
            _park(debug, addresses['done'])
            assert _word(debug, addresses['reloaded']) == 0
            debug.workspace_seal(timeout_ms=60000)
            facts = _snapshot(debug, control['inputs'], finished=True)
            exit_code = _exit_code(debug.run(timeout_ms=10000), qemu=True)
        assert owner.poll() == 0
    assert not folder.exists() and exit_code == 42
    return dict(pid=os.getpid(), exit_code=exit_code, **facts)


def _checkpointed(runtime, database, folder, offsets, inputs):
    with Project.create(database, folder / 'PARENT.COM', image='com') as project:
        with _launch(project, runtime, folder) as debug:
            owner = debug.vm.process
            base = _runtime_base(debug)
            addresses = {k: base + v for k, v in offsets.items()}
            _park(debug, addresses['between'])
            assert _word(debug, addresses['saved']) == 0 and _word(debug, addresses['reloaded']) == 0xffff
            sealed = debug.workspace_seal(timeout_ms=60000)
            _snapshot(debug, inputs, finished=False)
            checkpoint = sealed['checkpoint']
            pin = project.debug_state_info(checkpoint)['sha256']
        assert owner.poll() == 0
    prior = folder.with_name('preserved')
    assert _inventory(folder) == inputs
    folder.rename(prior)
    result = receive(__file__, dict(database=str(database), folder=str(folder), addresses=addresses,
                                   generation=sealed['workspace']['generation']['artifact'],
                                   checkpoint=checkpoint, checkpoint_sha256=pin, inputs=inputs,
                                   emulator=digest(runtime['qemu'])))
    assert not folder.exists() and _inventory(prior) == inputs
    return dict(checkpoint_sha256=pin, **{k: v for k, v in result.items() if k != 'pid'})


def _reference(emulator, database, folder, offsets, inputs):
    with Project.create(database, folder / 'PARENT.COM', image='com') as project:
        project.analyze(max_instructions=512)
        with project.debugger(emulator, folder, backend='dosbox') as debug:
            owner = debug.rpc.process
            addresses = {k: debug.static_base + v for k, v in offsets.items()}
            reference_park(debug, addresses['between'], qemu=False)
            assert debug.memory(addresses['saved'], length=4)['hex'] == '0000ffff'
            assert (folder / 'SLOT.CFG').read_bytes() == _CONFIG and not (folder / 'RELOAD.CFG').exists()
            reference_park(debug, addresses['done'], qemu=False)
            assert debug.memory(addresses['reloaded'], length=2)['hex'] == '0000'
            exit_code = _exit_code(debug.run(timeout_ms=10000, fast_forward=True), qemu=False)
        assert owner.poll() == 0
    assert exit_code == 42 and all(digest(folder / name) == pin for name, pin in inputs.items())
    saved, reloaded = folder / 'SLOT.CFG', folder / 'RELOAD.CFG'
    assert saved.read_bytes() == reloaded.read_bytes() == _CONFIG
    return dict(exit_code=exit_code, saved_sha256=digest(saved), reloaded_sha256=digest(reloaded))


@pytest.mark.parametrize('backend', ['qemu-dos', 'dosbox'])
def test_freecom_config_copy_and_reopen(tmp_path, backend, monkeypatch, record_property, request):
    monkeypatch.setenv('FDISBULL_TARGET_STORE', str(tmp_path / 'objects'))
    qemu = backend == 'qemu-dos'
    required = ['FDISBULL_FREEDOS_RUNTIME', 'NASM']
    if not qemu:
        required.append('FDISBULL_DOSBOX')
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        reason = 'FreeCOM configuration test requires ' + ', '.join(missing)
        if os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1' or request.config.getoption('--require-native'):
            pytest.fail(reason)
        pytest.skip(reason)
    runtime = _inputs() if qemu else None
    emulator = runtime['qemu'] if qemu else os.environ['FDISBULL_DOSBOX']
    pin = digest(emulator)
    code, offsets = _parent(tmp_path, os.environ['NASM'])
    folder = tmp_path / 'input'
    folder.mkdir()
    for name, data in [('PARENT.COM', code), ('COMMAND.COM', _shell()), ('INPUT.CFG', _CONFIG)]:
        (folder / name).write_bytes(data)
    inputs = _inventory(folder)
    database = tmp_path / 'freecom.fdb'
    if qemu:
        facts = _checkpointed(runtime, database, folder, offsets, inputs)
    else:
        facts = _reference(emulator, database, folder, offsets, inputs)
    assert digest(emulator) == pin and sha256(_shell()).hexdigest() == inputs['COMMAND.COM']
    assert facts['saved_sha256'] == facts['reloaded_sha256'] == inputs['INPUT.CFG']
    facts.update(program_sha256=inputs['PARENT.COM'], shell_sha256=inputs['COMMAND.COM'],
                 fixture_sha256=inputs['INPUT.CFG'], executable_sha256=pin)
    for key, value in facts.items():
        record_property(key, value)


if __name__ == '__main__':
    print(json.dumps(_cold(json.load(sys.stdin))))
