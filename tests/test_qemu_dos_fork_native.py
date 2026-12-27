"""An isolated native DOS progress fork must leave both parent owners intact."""
from functools import wraps
import json
import os
import struct

import pytest

from fdisbull.cli import main, respond
from fdisbull.project import Project
from fdisbull.qemu_dos_checkpoint import FORMAT, WORKSPACE_FORMAT
from fdisbull.qemu_machine import QemuMachine
from support.dos_process_fixture import assemble, digest
from test_qemu_dos_process_native import (
    assert_completion, launch_options, number, process_disk, process_record,
    process_runtime, read_bytes,
)
from test_qemu_dos_workspace_native import _mz


# Both launch forms enter the same payload at CS:0100. The guest independently
# checks the edited data and the full low 32 bits of the restored register.
CHILD_EAX = 0x1234002A
PROGRAM = r'''
bits 16
org 100h
entry:
    nop
    cmp word [cs:counter], 7
    je parent
    cmp word [cs:counter], 8
    jne wrong
    cmp eax, 1234002ah
    jne wrong
    mov ax, 4c2ah
    int 21h
parent:
    mov ax, 4c07h
    int 21h
wrong:
    mov ax, 4cffh
    int 21h
counter: dw 7
    db 'FRK1'
    dw entry-$$, counter-$$
'''


@pytest.fixture
def owners(monkeypatch):
    """Record actual spawns including temporary fork and replacement machines."""
    processes = []
    original = QemuMachine.__init__

    @wraps(original)
    def observe(machine, *args, **kwargs):
        previous = kwargs.get('on_spawn')

        def spawned(process):
            processes.append(process)
            if previous is not None:
                previous(process)

        return original(machine, *args, **dict(kwargs, on_spawn=spawned))

    monkeypatch.setattr(QemuMachine, '__init__', observe)
    yield processes
    assert all(p.poll() is not None for p in processes), 'An owned QEMU process was not reaped'


def _states(project):
    return {item['id']: item['sha256'] for item in project.debug_artifacts()['artifacts']
            if item['kind'] == 'state'}


def _snapshot(debug, entry, counter):
    mapping = process_record(debug)['source_mapping']
    base = number(mapping['runtime_base'])
    assert number(mapping['static_base']) == debug.project.regions(1)[0].start
    regs = debug.registers()
    assert number(regs['linear_pc']) == base + entry
    bank = regs['registers']
    eax = int(bank['rax' if 'rax' in bank else 'eax'], 16) & 0xffffffff
    return dict(pc=regs['linear_pc'], registers=bank, mode=regs['cpu_mode'], eax=eax,
                counter=read_bytes(debug, base + counter, 2).hex(),
                virtual_ns=debug.clock_observe()['virtual_ns'])


@pytest.mark.parametrize('kind', ['com', 'mz', 'directory'])
def test_native_dos_fork_preserves_parent_and_resumes_child(
        tmp_path, process_runtime, process_disk, owners, kind, record_property, capsys):
    workspace = kind == 'directory'
    program = 'mz' if workspace else kind
    fmt = WORKSPACE_FORMAT if workspace else FORMAT
    tool = os.environ.get('FDISBULL_QEMU_IMG')
    if not tool or not process_runtime['firmware']:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1':
            pytest.fail('The DOS fork gate requires qemu-img and firmware')
        pytest.skip('Supply FDISBULL_QEMU_IMG and FDISBULL_QEMU_DOS_FIRMWARE')
    payload = assemble(tmp_path, 'fork-counter', PROGRAM, process_runtime['nasm'])
    assert payload[-8:-4] == b'FRK1'
    entry, counter = struct.unpack('<HH', payload[-4:])
    image = _mz(payload) if program == 'mz' else payload
    header = int.from_bytes(image[8:10], 'little') * 16 if program == 'mz' else 0
    prefix = len(image) - header - len(payload)
    entry, counter = prefix + entry, prefix + counter
    assert image[header + counter:header + counter + 2] == b'\x07\x00'
    game = tmp_path / 'game'
    game.mkdir()
    source = game / ('COUNT.EXE' if program == 'mz' else 'COUNT.COM')
    source.write_bytes(image)
    path = tmp_path / 'progress.fdb'
    exe = str(process_runtime['executable'])
    options = launch_options(process_runtime, process_disk, qemu_clock='virtual',
                             qemu_checkpoint_tool=tool, boot_timeout_ms=60000)
    original_boot = digest(process_runtime['boot_image'])
    if workspace:
        options.update(dos_boot_image=str(process_runtime['boot_image']), dos_file_mode='checkpointed',
                       boot_timeout_ms=180000)
        (game / 'COUNT.DAT').write_bytes(b'unchanged')
    with Project.create(path, source, **({'image': 'com'} if program == 'com' else {})) as project:
        assert project.meta['format'] == program.upper()
        static = project.regions(1)[0].start + counter
        with project.debugger(exe, game, **options) as live:
            owner = live.vm.process
            initial = _snapshot(live, entry, counter)
            assert initial['counter'] == '0700' and initial['eax'] != CHILD_EAX
            parent = live.save_state('parent.qcow2')
            assert parent['metadata']['format'] == fmt
            original = project.debug_state_info(parent['artifact'])
            assert original['sha256'] == parent['sha256']
            assert _snapshot(live, entry, counter) == initial

            def unchanged(start):
                assert live.vm.process is owner and owner.poll() is None
                assert owners[start:] and all(p.poll() is not None for p in owners[start:])
                assert _snapshot(live, entry, counter) == initial
                assert project.debug_state_info(parent['artifact']) == original
                assert source.read_bytes() == image

            edit = dict(address=static, expected_hex='0700', data_hex='0800')
            arguments = dict(artifact=parent['artifact'], executable=exe, game_dir=str(game),
                name='child.qcow2', memory=[edit],
                registers=dict(eax=dict(expected=initial['eax'], value=CHILD_EAX)), **options)
            if kind == 'com':
                prior = _states(project)
                start = len(owners)
                with pytest.raises(ValueError, match='(?i)expected|mismatch'):
                    project.debug_fork_state(**dict(arguments, memory=[dict(edit, expected_hex='0600')]))
                unchanged(start)
                assert _states(project) == prior

            start = len(owners)
            if workspace:
                args = ['debug-fork-state', str(path), parent['artifact'], '--executable', exe,
                        '--game-dir', str(game), '--name', 'child.qcow2', '--memory', json.dumps([edit]),
                        '--registers', json.dumps(arguments['registers'])]
                for key, value in options.items():
                    args.extend(['--' + key.replace('_', '-'), str(value)])
                capsys.readouterr()
                code = main(args)
                response = json.loads(capsys.readouterr().out)
                assert code == 0 and response['ok'], response
                child = response['result']
            elif kind == 'mz':
                response = respond(dict(method='debug-fork-state', params=dict(project=str(path), **arguments)))
                assert response['ok'], response
                child = response['result']
            else:
                child = project.debug_fork_state(**arguments)
            unchanged(start)
            assert child['artifact'] != parent['artifact'] and child['sha256'] != parent['sha256']
            assert child['metadata']['format'] == fmt
            derivation = child['metadata']['derivation']
            assert derivation['parent_artifact'] == parent['artifact']
            assert derivation['parent_sha256'] == parent['sha256']
            assert derivation['guest_execution_during_edits'] is False
            assert derivation['virtual_ns'] == initial['virtual_ns'] and derivation['linear_pc'] == initial['pc']
            for field in ('memory', 'registers'):
                edits = derivation['edits'][field]
                assert isinstance(edits, list) and len(edits) == 1
        assert owner.poll() is not None

    with Project(path) as reopened:
        expected = {item['artifact']: item['sha256'] for item in (parent, child)}
        assert _states(reopened) == expected
        assert reopened.debug_state_info(child['artifact'])['metadata']['derivation'] == derivation
        with reopened.debugger(exe, game, **options) as session:
            fresh = session.vm.process
            restored = session.load_state(child['artifact'])
            assert fresh.poll() is not None and restored['source_binding_restored']
            child_owner = session.vm.process
            changed = _snapshot(session, entry, counter)
            assert changed['pc'] == initial['pc'] and changed['virtual_ns'] == initial['virtual_ns']
            assert changed['counter'] == '0800' and changed['eax'] == CHILD_EAX
            assert_completion(session, session.run(timeout_ms=10000), exit_code=42)
        assert child_owner.poll() is not None
        with reopened.debugger(exe, game, **options) as session:
            fresh = session.vm.process
            restored = session.load_state(parent['artifact'])
            assert fresh.poll() is not None and restored['source_binding_restored']
            parent_owner = session.vm.process
            assert _snapshot(session, entry, counter) == initial
            assert_completion(session, session.run(timeout_ms=10000), exit_code=7)
        assert parent_owner.poll() is not None
        assert _states(reopened) == expected
        assert reopened.debug_state_info(parent['artifact']) == original
    assert source.read_bytes() == image
    assert digest(process_disk['image']) == process_disk['prepared_sha256']
    assert digest(process_runtime['boot_image']) == original_boot
    if workspace:
        assert (game / 'COUNT.DAT').read_bytes() == b'unchanged'
    record_property('source_sha256', digest(source))
    record_property('parent_sha256', parent['sha256'])
    record_property('child_sha256', child['sha256'])
    record_property('stopped_virtual_ns', initial['virtual_ns'])
    record_property('reaped_owners', len(owners))
