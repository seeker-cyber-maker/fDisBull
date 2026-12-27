"""Startup budget and owned serial descriptor regressions, without a guest OS."""
import socket
import time
from types import SimpleNamespace

import pytest

from fdisbull import qemu_machine
from fdisbull.dosbox_rpc import DebuggerError


@pytest.mark.parametrize('identity_elapsed', [.4, .6])
def test_identity_probe_and_control_startup_share_one_machine_budget(
        tmp_path, monkeypatch, identity_elapsed):
    executable = tmp_path / 'authored-qemu'
    executable.write_bytes(b'authored identity fixture')
    executable.chmod(0o700)
    image = tmp_path / 'authored-disk.img'
    image.write_bytes(bytes(510) + b'\x55\xaa')
    now, probes, spawned, controls, queries = [100.0], [], [], [], []
    monkeypatch.setattr(qemu_machine.time, 'monotonic', lambda: now[0])

    def identity(command, **options):
        probes.append(options['timeout'])
        now[0] += identity_elapsed
        return 'QEMU emulator version 9.2.4\n'

    class Process:
        stdin = stdout = None

        def __init__(self, *args, **options):
            self.alive = True
            spawned.append(self)

        def poll(self):
            return None if self.alive else 0

        def terminate(self):
            self.alive = False

        def wait(self, *, timeout):
            assert not self.alive
            return 0

    class Control:
        def __init__(self, path, process, deadline):
            controls.append(deadline)
            now[0] += .05

        def call(self, method, *, timeout_ms):
            assert method == 'query-commands'
            queries.append((timeout_ms, self.operation_deadline))
            return []

        def close(self):
            pass

    monkeypatch.setattr(qemu_machine.subprocess, 'check_output', identity)
    monkeypatch.setattr(qemu_machine.subprocess, 'Popen', Process)
    monkeypatch.setattr(qemu_machine, 'QemuControl', Control)
    from support.qemu_image_fixture import AuthoredImageProof
    monkeypatch.setattr('fdisbull.qemu_image.admit',lambda vm,deadline:AuthoredImageProof(vm))
    machine = qemu_machine.QemuMachine.__new__(qemu_machine.QemuMachine)
    if identity_elapsed > .5:
        with pytest.raises(DebuggerError, match='startup deadline'):
            machine.__init__(executable, boot_image=image, timeout_ms=500)
        assert spawned == [] and controls == [] and queries == []
        assert machine.temporary is None
    else:
        machine.__init__(executable, boot_image=image, timeout_ms=500)
        try:
            assert controls == [100.5]
            assert len(queries) == 1 and 49 <= queries[0][0] <= 50
            assert queries[0][1] == 100.5
            assert machine.qmp.operation_deadline is None
        finally:
            machine.close()
        assert spawned[0].poll() == 0 and machine.temporary is None
    assert probes == [.5]


def test_closing_machine_closes_its_unix_serial_client_descriptor(tmp_path, monkeypatch):
    # The socket pair supplies real descriptor/EOF behavior while connect is
    # isolated from hosts that forbid creating a listening Unix socket.
    stream, peer = socket.socketpair()
    paths = []
    endpoint = SimpleNamespace(connect=paths.append, close=stream.close)
    monkeypatch.setattr(qemu_machine.socket, 'socket', lambda *args: endpoint)
    machine = qemu_machine.QemuMachine.__new__(qemu_machine.QemuMachine)
    machine.transport = 'unix'
    machine.rpc_path = tmp_path / 'rpc.sock'
    machine._channels = []
    machine.gdb = machine.qmp = machine.process = machine.temporary = None
    machine.close_observer = None
    peer.settimeout(.5)
    try:
        assert machine.serial(time.monotonic() + 1) is endpoint
        assert paths == [str(machine.rpc_path)]
        stream.sendall(b'owned channel')
        assert peer.recv(13) == b'owned channel'
        machine.close()
        assert stream.fileno() == -1 and peer.recv(1) == b''
        machine.close()  # Closing the owner twice cannot reopen the channel.
    finally:
        stream.close()
        peer.close()


@pytest.mark.skipif(qemu_machine.os.name != 'posix', reason='Unix socket path limit')
def test_machine_socket_paths_use_the_encoded_length_and_one_cleanup_owner(monkeypatch):
    from pathlib import Path
    import os
    import stat
    import tempfile

    with tempfile.TemporaryDirectory(dir='/tmp', prefix='fdb-test-') as tmp:
        local = Path(tmp)
        for suffix, separate in (('short', False), ('é' * 32, True)):
            bulk = local / suffix
            bulk.mkdir()
            monkeypatch.setattr(tempfile, 'tempdir', str(bulk))
            owner = qemu_machine._MachineFiles()
            try:
                root = Path(owner.name)
                assert root.parent == bulk
                rpc, qmp, gdb = owner.unix_endpoints()
                assert rpc.parent == qmp.parent == gdb.parent
                assert (qmp.parent != root) is separate
                assert len(str(root / 'qmp.sock')) < 104
                assert (len(os.fsencode(root / 'qmp.sock')) >= 104) is separate
                assert all(len(os.fsencode(p)) < 104 for p in (rpc, qmp, gdb))
                assert stat.S_IMODE(qmp.parent.stat().st_mode) & 0o077 == 0
                (root / 'boot.log').write_bytes(b'test')
                assert not separate or not (qmp.parent / 'boot.log').exists()
            finally:
                owner.cleanup()
                owner.cleanup()
            assert not root.exists() and not qmp.parent.exists() and bulk.is_dir()


@pytest.mark.skipif(qemu_machine.os.name != 'posix', reason='Unix and FIFO paths')
@pytest.mark.parametrize('transport', ['unix', 'pipe'])
def test_failed_start_releases_just_the_owned_directories(tmp_path, monkeypatch, transport):
    from pathlib import Path
    import tempfile

    executable = tmp_path / 'qemu'
    executable.write_bytes(b'authored identity fixture')
    executable.chmod(0o700)
    image = tmp_path / 'boot.img'
    image.write_bytes(bytes(510) + b'\x55\xaa')
    bulk = tmp_path / ('nested-' * 20)
    bulk.mkdir()
    sentinel = bulk / 'unrelated'
    sentinel.write_text('keep')
    monkeypatch.setattr(tempfile, 'tempdir', str(bulk))
    monkeypatch.setattr(qemu_machine.subprocess, 'check_output',
                        lambda *a, **kw: 'QEMU emulator version 9.2.4\n')
    machine = qemu_machine.QemuMachine.__new__(qemu_machine.QemuMachine)
    observed = []

    def refuse(command, **options):
        root = Path(options['cwd'])
        endpoints = machine.rpc_path.parent
        assert machine.gdb_path.parent == endpoints and root.parent == bulk
        if transport == 'unix':
            assert endpoints != root
            assert command[command.index('-qmp') + 1] == f'unix:{endpoints / "qmp.sock"},server=on,wait=off'
        else:
            assert command[command.index('-qmp') + 1] == 'stdio' and endpoints == root
        observed.append((root, endpoints))
        raise OSError('authored start refusal')

    monkeypatch.setattr(qemu_machine.subprocess, 'Popen', refuse)
    with pytest.raises(DebuggerError, match='authored start refusal'):
        machine.__init__(executable, boot_image=image, transport=transport)
    root, endpoints = observed[0]
    assert len(observed) == 1 and not root.exists() and not endpoints.exists()
    assert machine.temporary is None and sentinel.read_text() == 'keep'
    machine.close()
