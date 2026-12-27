"""Owned macOS spectator. Only the parent has access to a debugger or guest."""
import hashlib
import os
from pathlib import Path
import selectors
import struct
import subprocess
import sys
import tempfile
import threading
import time

from .debug_errors import DebuggerError


_SOURCE = Path(__file__).with_name('native_runtime') / 'qemu-spectator.m'
_RECEIPT = struct.Struct('>III32s')


def supported():
    return sys.platform == 'darwin' and _SOURCE.is_file() and os.access('/usr/bin/clang', os.X_OK)


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('Native spectator presentation deadline expired')
    return remaining


def _exchange(child, packet, deadline, cancelled):
    """No text commands or callbacks. Complete one frame before accepting its receipt."""
    def wait(events):
        while not cancelled.is_set():
            if events.select(min(0.05, _remaining(deadline))):
                return
        raise ValueError('Native spectator presentation revoked')

    receipt = bytearray()
    with selectors.DefaultSelector() as events:
        events.register(child.stdin, selectors.EVENT_WRITE)
        while packet:
            wait(events)
            try:
                n = os.write(child.stdin.fileno(), packet[:65536])
            except BlockingIOError:
                continue
            if n <= 0:
                raise DebuggerError('Native spectator stopped accepting pixels')
            packet = packet[n:]
        events.unregister(child.stdin)
        events.register(child.stdout, selectors.EVENT_READ)
        while len(receipt) < _RECEIPT.size:
            wait(events)
            try:
                block = os.read(child.stdout.fileno(), _RECEIPT.size - len(receipt))
            except BlockingIOError:
                continue
            if not block:
                raise DebuggerError('Native spectator closed without a visible window receipt')
            receipt.extend(block)
    _remaining(deadline)
    return _RECEIPT.unpack(receipt)


class NativeWindow:
    """One nonactivating panel per explicit request, never relaunched on refresh."""
    def __init__(self, deadline, check=lambda: None):
        if not supported():
            raise ValueError('Native QEMU DOS window requires macOS, the packaged helper and Apple clang')
        self._io = threading.Lock()
        self._cancelled = threading.Event()
        self.child = None
        self.frame = self.number = None
        self.directory = tempfile.TemporaryDirectory(prefix='fdb-view-')
        work = self.directory.name
        # No inherited user arguments, paths to QMP, debugger descriptors or credentials.
        env = dict(PATH='/usr/bin:/bin', TMPDIR=work, HOME=work)
        exe = str(Path(work) / 'spectator')
        try:
            for command in (['/usr/bin/xcode-select', '-p'],
                            ['/usr/bin/clang', '-fobjc-arc', '-O2', '-framework', 'Cocoa',
                             str(_SOURCE.resolve()), '-o', exe]):
                check()
                subprocess.run(command, cwd=work, env=env, check=True, timeout=_remaining(deadline),
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            check()
            _remaining(deadline)
            self.child = subprocess.Popen([exe], cwd=work, env=env, close_fds=True, bufsize=0,
                                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                          stderr=subprocess.DEVNULL)
            for pipe in (self.child.stdin, self.child.stdout):
                os.set_blocking(pipe.fileno(), False)
        except BaseException as error:
            self.close()
            if isinstance(error, subprocess.TimeoutExpired):
                raise TimeoutError('Native spectator build timed out') from error
            if isinstance(error, (OSError, subprocess.CalledProcessError)):
                raise DebuggerError('Native spectator requires working Apple command line tools and an executable temporary directory') from error
            raise

    def update(self, image, deadline):
        w, h = image.size
        if (image.mode != 'RGB' or not 1 <= w <= 8192 or not 1 <= h <= 8192
                or 3*w*h > 64*1024*1024):
            raise ValueError('Unsupported native spectator dimensions or format')
        rgb = image.tobytes()
        expected = hashlib.sha256(rgb).digest()
        with self._io:
            if self._cancelled.is_set():
                raise ValueError('Native window already revoked')
            window, width, height, digest = _exchange(
                self.child, memoryview(struct.pack('>II', w, h) + rgb), deadline, self._cancelled)
            if (not window or self.number not in (None, window) or (width, height) != image.size
                    or expected != digest or self.child.poll() is not None):
                raise DebuggerError('Native spectator did not confirm the requested window and RGB')
            self.number = window
            self.frame = dict(width=w, height=h, rgb_sha256=expected.hex(),
                              stopped=True, completed_guest_frame=None, guest_frame_id=None)

    def state(self):
        child = self.child
        active = self.frame is not None and child is not None and child.poll() is None
        return dict(mode='native-window', native_window=active, enabled=active,
                    window_number=self.number if active else None,
                    source='qemu_display_surface', refresh='explicit-stopped', view_only=True,
                    host_input_capture=False, host_keyboard_forwarded=False, host_mouse_forwarded=False,
                    frame=dict(self.frame) if active else None)

    def close(self):
        self._cancelled.set()
        # Avoid closing descriptors out from under nonblocking I/O. The exchange
        # checks cancellation at least once per 50 ms while waiting for the peer.
        with self._io:
            child, self.child = self.child, None
        try:
            if child is not None:
                child.stdin.close()
                child.stdout.close()
                try:
                    child.wait(timeout=0.25)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=1)
        finally:
            self.directory.cleanup()
