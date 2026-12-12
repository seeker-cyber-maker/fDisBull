"""Opt-in, local watch-only Tk viewer for paused Rust-DOS screenshots.

Only RGB24 travels to the child. Receipts confirm Tk mapping and image
installation, not visibility to a human or an exact renderer boundary.
The emulator stays headless. There is no guest input or network protocol.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import selectors
import struct
import subprocess
import sys
import time


_HEADER = struct.Struct("!II")


def _size(width, height):
    if (any(type(v) is not int or not 1 <= v <= 4096 for v in (width, height))
            or width * height > 4 * 1024 * 1024):
        raise ValueError("Invalid viewer frame geometry")
    return width * height * 3


def _deadline(timeout):
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 30:
        raise ValueError("Viewer timeout must be positive and at most 30 seconds")
    return time.monotonic() + timeout


def _display():
    if os.name != "posix":
        raise ValueError("Rust-DOS viewer requires POSIX pipes")
    if sys.platform != "darwin" and not re.fullmatch(r"(?:unix)?:[0-9]+(?:\.[0-9]+)?",
                                                     os.environ.get("DISPLAY", "")):
        raise ValueError("Rust-DOS viewer requires a local mapped display")


class RustDOSViewer:
    """One child process. No reader thread, network service or temporary images."""

    def __init__(self, *, timeout=5.0):
        _display()
        deadline = _deadline(timeout)
        self._receipt = {"mapped": False, "presentations": 0}
        # Use the installed module as a standalone stdlib program. Keep the
        # parent's debugger, session state and application paths out of Tk.
        env = {key: os.environ[key] for key in (
            "HOME", "PATH", "LANG", "LC_ALL", "TMPDIR", "XAUTHORITY", "DISPLAY",
            "XDG_RUNTIME_DIR", "SYSTEM_VERSION_COMPAT",
        ) if key in os.environ}
        if sys.platform == "darwin":
            env.pop("DISPLAY", None)
        self.process = subprocess.Popen(
            [sys.executable, "-I", "-S", "-B", str(Path(__file__).resolve()), "--viewer"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            bufsize=0, env=env, start_new_session=True,
        )
        try:
            for stream in (self.process.stdin, self.process.stdout):
                os.set_blocking(stream.fileno(), False)
            self._receive(deadline, 0)
        except BaseException:
            self.close()
            raise

    @staticmethod
    def _wait(stream, mode, deadline):
        with selectors.DefaultSelector() as selector:
            selector.register(stream, mode)
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                raise ValueError("Rust-DOS viewer handshake timed out")

    def _receive(self, deadline, number):
        data = bytearray()
        while not data.endswith(b"\n"):
            self._wait(self.process.stdout, selectors.EVENT_READ, deadline)
            part = os.read(self.process.stdout.fileno(), 1024)
            if not part or len(data) + len(part) > 1024:
                raise ValueError("Rust-DOS viewer closed or failed to map. Check Tk and the local display")
            data.extend(part)
        reply = json.loads(data)
        if (not isinstance(reply, dict) or reply.get("mapped") is not True
                or reply.get("pid") != self.process.pid or reply.get("presentations") != number
                or self.process.poll() is not None):
            raise ValueError("Rust-DOS viewer did not confirm the requested mapped image")
        self._receipt = reply

    def present(self, meta, rgb, *, timeout=2.0):
        width, height = meta["width"], meta["height"]
        if (not isinstance(rgb, bytes) or len(rgb) != _size(width, height)
                or meta.get("frame_sha256") != hashlib.sha256(rgb).hexdigest()):
            raise ValueError("Rust-DOS viewer RGB payload does not match its receipt")
        if self.process.poll() is not None:
            self.close()
            raise ValueError("Rust-DOS viewer is closed")
        deadline = _deadline(timeout)
        try:
            stream = self.process.stdin
            for payload in (_HEADER.pack(width, height), rgb):
                pending = memoryview(payload)
                while pending:
                    self._wait(stream, selectors.EVENT_WRITE, deadline)
                    pending = pending[os.write(stream.fileno(), pending):]
            self._receive(deadline, self._receipt["presentations"] + 1)
            if any(self._receipt.get(k) != meta[k] for k in ("width", "height", "frame_sha256")):
                raise ValueError("Rust-DOS viewer frame identity mismatch")
            return self.status()
        except BaseException:
            self.close()
            raise

    def status(self):
        code = self.process.poll()
        return dict(self._receipt, mapped=code is None and self._receipt["mapped"],
                    running=code is None, reaped=code is not None, returncode=code,
                    watch_only=True, source="paused native RGB24", guest_input=False)

    def close(self):
        self.process.stdin.close()  # EOF also closes the window on parent exit.
        try:
            self.process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=2)
        finally:
            self.process.stdout.close()
        return self.status()


def _child():
    import tkinter as tk

    _display()
    # loadtk avoids Tk's implicit per-user interactive startup files.
    root = tk.Tk(useTk=False)
    root.loadtk()
    root.title("fDisBull · Rust-DOS · watch only")
    label = tk.Label(root, text="Waiting for a paused Rust-DOS frame", width=48, height=6,
                     background="black", foreground="white", borderwidth=0)
    label.pack()
    root.update()
    received = bytearray()
    number = 0
    os.set_blocking(0, False)

    def acknowledge(**fields):
        root.update_idletasks()
        mapped = root.state() == "normal" and root.winfo_viewable() and label.winfo_ismapped()
        print(json.dumps(dict(mapped=bool(mapped), pid=os.getpid(), presentations=number,
                              **fields)), flush=True)
        if not mapped:
            root.destroy()

    def poll():
        nonlocal number
        try:
            while True:
                try:
                    data = os.read(0, 65536)
                except BlockingIOError:
                    break
                if not data:
                    root.destroy()
                    return
                received.extend(data)
                if len(received) < _HEADER.size:
                    continue
                width, height = _HEADER.unpack_from(received)
                expected = _HEADER.size + _size(width, height)
                if len(received) > expected:
                    raise ValueError("Excess frame data")
                if len(received) == expected:
                    ppm = f"P6\n{width} {height}\n255\n".encode() + received[_HEADER.size:]
                    received.clear()
                    photo = tk.PhotoImage(master=root, data=ppm, format="PPM")
                    if (photo.width(), photo.height()) != (width, height):
                        raise ValueError("Unexpected Tk image dimensions")
                    label.configure(image=photo, width=0, height=0, text="")
                    label.image = photo
                    # Hash the installed Tk pixels, independently of the pipe
                    # payload. No desktop or window capture is involved.
                    image = label.cget("image")
                    rendered = root.tk.call(image, "data", "-format", "ppm")
                    pixels = memoryview(rendered)[-(expected - _HEADER.size):]
                    number += 1
                    acknowledge(width=width, height=height,
                                frame_sha256=hashlib.sha256(pixels).hexdigest())
                    break
            root.after(10, poll)
        except Exception:
            root.destroy()

    acknowledge()
    root.after(10, poll)
    root.mainloop()


if __name__ == "__main__" and sys.argv[1:] == ["--viewer"]:
    _child()
