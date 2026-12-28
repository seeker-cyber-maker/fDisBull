"""Serve a real JSON launch against a host-only QMP capability fixture."""
import io
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from fdisbull import cli, debugger, qemu_image, qemu_machine
from fdisbull.project import Project
from support.qemu_image_fixture import AuthoredImageProof


def test_json_virtual_clock_refusal_reaps_owner_without_fallback(tmp_path, monkeypatch, capsys):
    disk = tmp_path / 'boot.img'
    source = bytes(510) + b'\x55\xaa'
    disk.write_bytes(source)
    database = tmp_path / 'machine.fdb'
    with Project.create(database, disk, arch='x86', bits=16, base=0x7c00, entry=0x7c00):
        pass
    executable = tmp_path / 'fixture-qemu'
    executable.write_bytes(b'host test only')
    executable.chmod(0o700)

    # Keep real backend selection, machine startup, clock admission and cleanup.
    # The control fixture advertises query-replay and awaits owner cleanup.
    queries, machines, proofs = [], [], []

    class Control:
        def __init__(self, path, process, deadline, *, channel):
            self.socket = channel

        def call(self, method, *, timeout_ms):
            queries.append(method)
            if method == 'query-commands':
                return [{'name': 'query-replay'}]
            assert method == 'quit'
            return {}

        def close(self):
            self.socket.close()

    def admit(vm, deadline):
        machines.append(vm)
        proofs.append(AuthoredImageProof(vm))
        return proofs[-1]

    probe = Mock(return_value='QEMU emulator version 10.0.13\n')
    legacy = Mock(side_effect=AssertionError('Unexpected DOSBox launch'))
    monkeypatch.setattr(debugger, 'DebugSession', legacy)
    monkeypatch.setattr(qemu_machine.subprocess, 'check_output', probe)
    monkeypatch.setattr(qemu_machine, 'QemuControl', Control)
    monkeypatch.setattr(qemu_image, 'admit', admit)
    requests = [
        dict(id=1, method='debug-launch', params=dict(
            project=str(database), game_dir=str(tmp_path), backend='qemu-dos',
            executable=str(executable), qemu_clock='virtual', qemu_transport='pipe')),
        dict(id=2, method='debug-runs', params=dict(project=str(database))),
    ]
    wire = b''.join(json.dumps(request).encode() + b'\n' for request in requests)
    monkeypatch.setattr(sys, 'stdin', SimpleNamespace(buffer=io.BytesIO(wire)))
    read_fd, write_fd = os.pipe()
    with os.fdopen(read_fd, 'rb') as reader, os.fdopen(write_fd, 'wb') as writer:
        owner = Mock(stdin=writer, stdout=reader)
        owner.poll.return_value = None
        owner.wait.return_value = 0
        spawn = Mock(return_value=owner)
        monkeypatch.setattr(qemu_machine.subprocess, 'Popen', spawn)
        assert cli.serve() == 0
        assert reader.closed and writer.closed

    refused, history = map(json.loads, capsys.readouterr().out.splitlines())
    assert refused['id'] == 1 and refused['ok'] is False and 'result' not in refused
    assert refused['error']['type'] == 'DebuggerError'
    assert 'requires the fDisBull clock extension API 1' in refused['error']['message']
    assert history['id'] == 2 and history['ok'] and history['result']['runs'] == []
    legacy.assert_not_called()
    probe.assert_called_once()
    assert probe.call_args.args[0] == [str(executable.resolve()), '--version']
    spawn.assert_called_once()
    command = spawn.call_args.args[0]
    assert command[0] == str(executable.resolve()) and '-S' in command and '-icount' in command
    assert queries == ['query-commands', 'quit']
    owner.terminate.assert_called_once_with()
    owner.wait.assert_called_once()
    owner.kill.assert_not_called()
    vm, = machines
    assert proofs[0].closed and vm._qemu_image_proof is None
    assert vm.qmp is vm.gdb is vm.temporary is None
    assert not Path(spawn.call_args.kwargs['cwd']).exists()
    assert disk.read_bytes() == source
