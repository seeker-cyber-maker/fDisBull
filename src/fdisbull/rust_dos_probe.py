"""Test-only probe for Rust-DOS as a possible DOSBox-X replacement.

This module is intentionally not wired into backend selection. It starts an
explicitly supplied Rust-DOS executable hidden, on a loopback debug-server
port, and exposes only the bounded operations a DOS session adapter would
need: status, text screen, typed input, screenshot and clean shutdown.

Rust-DOS's debug server is unauthenticated and local-only; every URL built
here is forced to 127.0.0.1. The caller owns the executable and the game
directory; the probe never downloads or builds Rust-DOS.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

DEBUG_SERVER_LINE = re.compile(
    r'Debug server listening on http://(127\.0\.0\.1|localhost):(\d+)/?')
MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_SCREENSHOT_BYTES = 16 * 1024 * 1024
MAX_LOG_LINES = 200


class RustDOSProbeError(RuntimeError):
    """The probe could not start, reach or drive Rust-DOS."""


def parse_debug_server_line(line):
    """Return the loopback port from a Rust-DOS debug-server line, or None."""
    match = DEBUG_SERVER_LINE.search(line or '')
    return int(match.group(2)) if match else None


class RustDOSProbe:
    def __init__(self, executable, game_dir, *, boot_timeout=30.0,
                 log_path=None):
        try:
            executable = Path(executable).expanduser().resolve(strict=True)
            game_dir = Path(game_dir).expanduser().resolve(strict=True)
        except FileNotFoundError:
            raise RustDOSProbeError(
                'Expected an existing Rust-DOS binary and game directory') from None
        if not executable.is_file() or not os.access(executable, os.X_OK):
            raise RustDOSProbeError('Expected an executable Rust-DOS binary')
        if not game_dir.is_dir():
            raise RustDOSProbeError('Expected an existing game directory')
        if any(c in str(executable) + str(game_dir) + str(log_path or '')
               for c in '\r\n\0'):
            raise RustDOSProbeError('Paths cannot contain line breaks or NUL')
        if not 0 < boot_timeout <= 300:
            raise RustDOSProbeError('boot_timeout must be between 0 and 300 seconds')
        self.executable = executable
        self.game_dir = game_dir
        self.boot_timeout = float(boot_timeout)
        self.log_path = Path(log_path).expanduser().resolve() if log_path else None
        self.process = None
        self.base_url = None
        self._lines = []
        self._reader = None
        self._lock = threading.Lock()

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()
        return False

    def start(self):
        if self.process is not None:
            raise RustDOSProbeError('Probe already started')
        arguments = [
            str(self.executable), '--hidden', '--mute', '--no-config',
            '--debug-server', '127.0.0.1:0', '-d', str(self.game_dir),
        ]
        environment = {key: value for key, value in os.environ.items()
                       if not key.startswith('SDL_')}
        environment['SDL_AUDIODRIVER'] = 'dummy'
        if self.log_path is not None:
            arguments.extend(['--log', str(self.log_path)])
        try:
            self.process = subprocess.Popen(
                arguments, cwd=str(self.game_dir), env=environment,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT)
        except OSError as error:
            raise RustDOSProbeError('Could not start Rust-DOS: '+str(error)) from None
        self._reader = threading.Thread(target=self._read_output, daemon=True)
        self._reader.start()
        deadline = time.monotonic() + self.boot_timeout
        try:
            while self.base_url is None:
                if self.process.poll() is not None:
                    raise RustDOSProbeError(
                        'Rust-DOS exited before its debug server started: '+self.tail())
                if time.monotonic() >= deadline:
                    raise RustDOSProbeError(
                        'Rust-DOS did not announce a debug server: '+self.tail())
                time.sleep(0.05)
        except BaseException:
            self.close()
            raise
        return self

    def _read_output(self):
        stream = self.process.stdout
        try:
            for raw in stream:
                line = raw.decode('utf-8', 'replace').rstrip('\r\n')
                port = parse_debug_server_line(line)
                with self._lock:
                    self._lines.append(line)
                    if len(self._lines) > MAX_LOG_LINES:
                        del self._lines[:-MAX_LOG_LINES]
                    if port is not None and self.base_url is None:
                        self.base_url = 'http://127.0.0.1:'+str(port)
        finally:
            try:
                stream.close()
            except OSError:
                pass

    def tail(self, count=20):
        with self._lock:
            return '\n'.join(self._lines[-count:])

    def _request(self, method, path, payload=None, *, timeout=10.0,
                 limit=MAX_JSON_BYTES):
        if self.base_url is None:
            raise RustDOSProbeError('Debug server is not available')
        data = None
        headers = {}
        if payload is not None:
            data = json.dumps(payload, separators=(',', ':')).encode()
            headers['content-type'] = 'application/json'
        request = Request(self.base_url+path, data=data, method=method,
                          headers=headers)
        try:
            with urlopen(request, timeout=timeout) as response:
                status = response.status
                body = response.read(limit+1)
        except HTTPError as error:
            body = error.read(limit)
            raise RustDOSProbeError(
                f'{method} {path} failed: HTTP {error.code} '
                + body.decode('utf-8', 'replace')[:300]) from None
        except (URLError, TimeoutError, OSError) as error:
            raise RustDOSProbeError(
                f'{method} {path} failed: {error}') from None
        if status != 200:
            raise RustDOSProbeError(f'{method} {path} failed: HTTP {status}')
        if len(body) > limit:
            raise RustDOSProbeError(f'{method} {path} exceeded its byte budget')
        return body

    def status(self, *, timeout=10.0):
        return json.loads(self._request('GET', '/api/status', timeout=timeout))

    def screen_text(self, *, timeout=10.0):
        return self._request('GET', '/api/screen/text?format=text',
                             timeout=timeout).decode('utf-8', 'replace')

    def type_text(self, text, *, timeout=30.0):
        if not isinstance(text, str) or not text:
            raise RustDOSProbeError('type_text needs non-empty text')
        self._request('POST', '/api/input/type', {'text': text},
                      timeout=timeout)

    def screenshot(self, *, timeout=30.0):
        return self._request('GET', '/api/screenshot', timeout=timeout,
                             limit=MAX_SCREENSHOT_BYTES)

    def wait_ready(self, timeout=None):
        deadline = time.monotonic() + (timeout or self.boot_timeout)
        last = None
        while True:
            if self.process.poll() is not None:
                raise RustDOSProbeError(
                    'Rust-DOS exited before it was ready: '+self.tail())
            try:
                last = self.status(timeout=2.0)
                if last.get('paused') is False:
                    return last
            except RustDOSProbeError:
                pass
            if time.monotonic() >= deadline:
                raise RustDOSProbeError(
                    'Rust-DOS did not become ready: '+json.dumps(last))
            time.sleep(0.1)

    def wait_for_screen_text(self, needle, *, timeout=30.0, interval=0.1):
        if not isinstance(needle, str) or not needle:
            raise RustDOSProbeError('wait_for_screen_text needs non-empty text')
        deadline = time.monotonic() + timeout
        text = ''
        while True:
            text = self.screen_text(timeout=2.0)
            if needle.casefold() in text.casefold():
                return text
            if self.process.poll() is not None:
                raise RustDOSProbeError(
                    'Rust-DOS exited while waiting for '+repr(needle)+': '
                    + self.tail())
            if time.monotonic() >= deadline:
                raise RustDOSProbeError(
                    'Screen never showed '+repr(needle)+': '+text[-500:])
            time.sleep(interval)

    def close(self, *, timeout=10.0):
        process = self.process
        if process is None:
            return
        if process.poll() is None:
            try:
                self._request('POST', '/api/control/quit', {}, timeout=2.0)
            except RustDOSProbeError:
                pass
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                process.terminate()
                try:
                    process.wait(timeout=5.0)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5.0)
        if self._reader is not None:
            self._reader.join(timeout=2.0)

    @property
    def returncode(self):
        process = self.process
        return process.returncode if process is not None else None
