"""Host-only checks for the bounded pixel protocol. No AppKit, VM or guest."""
import hashlib
import os
import subprocess
import sys
import tempfile
import threading
import time

from PIL import Image
import pytest

from fdisbull import qemu_native_window as window
from fdisbull.dosbox_rpc import DebuggerError


@pytest.fixture
def panel(tmp_path):
    p = object.__new__(window.NativeWindow)
    p.directory = tempfile.TemporaryDirectory(dir=tmp_path)
    p._io, p._cancelled = threading.Lock(), threading.Event()
    p.number = p.frame = p.child = None
    try:
        yield p
    finally:
        p.close()


@pytest.mark.parametrize('cause', ['digest', 'owner', 'zero', 'width', 'height', 'closed', 'ok'])
def test_frame_receipt_is_bound_to_window_and_backing_pixels(panel, monkeypatch, cause):
    from unittest.mock import Mock
    panel.child = Mock()
    panel.child.poll.return_value = None
    panel.number = 5
    rgb = bytes([0x25, 0x80, 0xee]) * 12
    def receive(child, packet, deadline, cancelled):
        assert packet.tobytes() == bytes.fromhex('0000000400000003') + rgb
        if cause == 'closed':
            child.poll.return_value = 3
        return (6 if cause == 'owner' else 0 if cause == 'zero' else 5,
                5 if cause == 'width' else 4, 4 if cause == 'height' else 3,
                hashlib.sha256(rgb if cause != 'digest' else b'').digest())
    monkeypatch.setattr(window, '_exchange', receive)
    image = Image.frombytes('RGB', (4,3), rgb)
    if cause == 'ok':
        panel.update(image, time.monotonic()+2)
        assert panel.state()['enabled']
        assert panel.state()['frame']['rgb_sha256'] == hashlib.sha256(rgb).hexdigest()
    else:
        with pytest.raises(DebuggerError):
            panel.update(image, time.monotonic()+2)
        assert not panel.state()['enabled']


@pytest.mark.skipif(os.name != 'posix', reason='native viewer uses POSIX pipe readiness')
@pytest.mark.parametrize('case', ['eof', 'timeout', 'cancel'])
def test_truncated_or_unresponsive_renderer_cannot_hold_owner(panel, case):
    from concurrent.futures import ThreadPoolExecutor
    code = ('import os, time; os.read(0, 11); os.write(1, bytes(10)); '
            + ('time.sleep(30)' if case != 'eof' else ''))
    child = panel.child = subprocess.Popen([sys.executable, '-I', '-B', '-c', code],
                                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
    for pipe in (child.stdin, child.stdout):
        os.set_blocking(pipe.fileno(), False)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(panel.update, Image.new('RGB', (1,1)),
                             time.monotonic() + (0.1 if case == 'timeout' else 10))
        if case == 'cancel':
            panel.close()
        error = dict(eof=DebuggerError, timeout=TimeoutError, cancel=ValueError)[case]
        with pytest.raises(error):
            future.result(timeout=2)
        assert future.done()
    if case == 'cancel':
        assert child.poll() is not None and not os.path.exists(panel.directory.name)


def test_missing_native_platform_declines_before_any_subprocess(monkeypatch):
    monkeypatch.setattr(window, 'supported', lambda: False)
    monkeypatch.setattr(subprocess, 'Popen', lambda *a, **kw: pytest.fail('unexpected subprocess'))
    with pytest.raises(ValueError, match='macOS'):
        window.NativeWindow(time.monotonic()+1)


@pytest.mark.parametrize('revoke_after', [1, 2])
def test_build_checks_cancellation_before_launch(monkeypatch, revoke_after):
    calls = []
    monkeypatch.setattr(window, 'supported', lambda: True)
    monkeypatch.setattr(subprocess, 'run', lambda cmd, **kw: calls.append(cmd))
    monkeypatch.setattr(subprocess, 'Popen', lambda *a, **kw: pytest.fail('late renderer launch'))
    def check():
        if len(calls) >= revoke_after:
            raise ValueError('build revoked')
    with pytest.raises(ValueError, match='build revoked'):
        window.NativeWindow(time.monotonic()+3, check)
    assert len(calls) == revoke_after
