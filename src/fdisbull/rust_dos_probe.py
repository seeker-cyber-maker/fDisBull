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
import math
import os
import re
import socket
import subprocess
import threading
import time
from http.client import HTTPConnection, HTTPException
from pathlib import Path

DEBUG_SERVER_LINE = re.compile(
    r'Debug server listening on http://(?:127\.0\.0\.1|localhost):([0-9]{1,5})/?\s*$')
MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_SCREENSHOT_BYTES = 16 * 1024 * 1024
MAX_LOG_LINES = 200


class RustDOSProbeError(RuntimeError):
    """The probe could not start, reach or drive Rust-DOS."""


def parse_debug_server_line(line):
    """Return the loopback port from a Rust-DOS debug-server line, or None."""
    match = DEBUG_SERVER_LINE.search(line or '')
    if match:
        port = int(match.group(1))
        if 0 < port <= 65535:
            return port
    return None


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
        self._port = None
        self._closed = False
        self._lines = []
        self._reader = None
        self._lock = threading.Lock()

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, exc_type, exc, traceback):
        try:
            self.close()
        except RustDOSProbeError as shutdown_error:
            if exc is None:
                raise
            exc.add_note(f'Rust-DOS shutdown also failed: {shutdown_error}')
        return False

    @property
    def base_url(self):
        if self._closed or self._port is None:
            return None
        return f'http://127.0.0.1:{self._port}'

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
        deadline = time.monotonic() + self.boot_timeout
        try:
            self._reader = threading.Thread(target=self._read_output, daemon=True)
            self._reader.start()
            while self._port is None:
                if self.process.poll() is not None:
                    raise RustDOSProbeError(
                        'Rust-DOS exited before its debug server started: '+self.tail())
                if time.monotonic() >= deadline:
                    raise RustDOSProbeError(
                        'Rust-DOS did not announce a debug server: '+self.tail())
                time.sleep(min(0.05, max(0, deadline - time.monotonic())))
        except BaseException:
            self._reap()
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
                    if port is not None and self._port is None:
                        self._port = port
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
        if self.base_url is None or self.process.poll() is not None:
            raise RustDOSProbeError('Debug server is not available')
        if not math.isfinite(timeout) or timeout <= 0:
            raise RustDOSProbeError('Request timeout must be positive and finite')
        data = None
        headers = {}
        if payload is not None:
            data = json.dumps(payload, separators=(',', ':')).encode()
            headers['content-type'] = 'application/json'

        # HTTPConnection connects directly and returns redirects to the caller.
        # An inactivity timeout alone lets a trickle of header bytes delay a poll
        # forever. Interrupt this connection when its entire request budget ends.
        deadline = time.monotonic() + timeout
        connection = HTTPConnection('127.0.0.1', self._port, timeout=timeout)
        timer = None
        try:
            connection.connect()
            sock = connection.sock

            def interrupt_read():
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

            timer = threading.Timer(max(0, deadline - time.monotonic()), interrupt_read)
            timer.daemon = True
            timer.start()
            connection.request(method, path, body=data, headers=headers)
            with connection.getresponse() as response:
                if response.status != 200:
                    raise RustDOSProbeError(f'{method} {path} failed: HTTP {response.status}')
                body = response.read(limit + 1)
                if time.monotonic() >= deadline:
                    raise RustDOSProbeError(f'{method} {path} timed out')
                if len(body) > limit:
                    raise RustDOSProbeError(f'{method} {path} exceeded its byte budget')
                if response.length:
                    raise RustDOSProbeError(f'{method} {path} returned an incomplete body')
                return body
        except (HTTPException, OSError) as error:
            raise RustDOSProbeError(f'{method} {path} failed: {error}') from None
        finally:
            if timer is not None:
                timer.cancel()
            connection.close()

    def _json_request(self, method, path, payload=None, *, timeout):
        raw = self._request(method, path, payload, timeout=timeout)
        try:
            data = json.loads(raw)
        except (UnicodeError, ValueError) as error:
            raise RustDOSProbeError(f'{method} {path} returned invalid JSON: {error}') from None
        if not isinstance(data, dict):
            raise RustDOSProbeError(f'{method} {path} returned an invalid JSON object')
        return data

    def status(self, *, timeout=10.0):
        return self._json_request('GET', '/api/status', timeout=timeout)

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
        timeout = self.boot_timeout if timeout is None else timeout
        if not math.isfinite(timeout) or timeout < 0:
            raise RustDOSProbeError('Readiness timeout must be finite and non-negative')
        deadline = time.monotonic() + timeout
        last = None
        while (remaining := deadline - time.monotonic()) > 0:
            if self.base_url is None or self.process.poll() is not None:
                raise RustDOSProbeError('Rust-DOS is not running: ' + self.tail())
            try:
                last = self.status(timeout=min(2.0, remaining))
                if last.get('paused') is False:
                    return last
            except RustDOSProbeError as error:
                last = str(error)
            time.sleep(min(0.1, max(0, deadline - time.monotonic())))
        raise RustDOSProbeError('Rust-DOS did not become ready: ' + json.dumps(last))

    def wait_for_screen_text(self, needle, *, timeout=30.0, interval=0.1):
        if not isinstance(needle, str) or not needle:
            raise RustDOSProbeError('wait_for_screen_text needs non-empty text')
        if not math.isfinite(timeout) or timeout < 0 or not math.isfinite(interval) or interval <= 0:
            raise RustDOSProbeError('Expected a finite timeout and positive polling interval')
        deadline = time.monotonic() + timeout
        text = ''
        while (remaining := deadline - time.monotonic()) > 0:
            text = self.screen_text(timeout=min(2.0, remaining))
            if needle.casefold() in text.casefold():
                return text
            time.sleep(min(interval, max(0, deadline - time.monotonic())))
        raise RustDOSProbeError('Screen never showed ' + repr(needle) + ': ' + text[-500:])

    def _reap(self):
        self._closed = True
        process = self.process
        try:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5.0)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5.0)
        finally:
            if self._reader is not None and self._reader.is_alive():
                self._reader.join(timeout=2.0)
            if self._reader is None or self._reader.ident is None:
                process.stdout.close()

    def close(self, *, timeout=10.0):
        """Require an acknowledged debug-server quit and a normal child exit."""
        if self.process is None or self._closed:
            return
        try:
            if not math.isfinite(timeout) or timeout <= 0:
                raise RustDOSProbeError('Shutdown timeout must be positive and finite')
            if self.process.poll() is not None:
                raise RustDOSProbeError(f'Rust-DOS exited before quit (code {self.returncode})')
            deadline = time.monotonic() + timeout
            reply = self._json_request('POST', '/api/control/quit', {},
                                       timeout=min(2.0, timeout))
            if reply.get('shutting_down') is not True:
                raise RustDOSProbeError('Rust-DOS did not acknowledge shutdown')
            try:
                code = self.process.wait(timeout=max(0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                raise RustDOSProbeError('Rust-DOS did not exit after acknowledging shutdown') from None
            if code != 0:
                raise RustDOSProbeError(f'Rust-DOS quit with exit code {code}')
        finally:
            self._reap()

    @property
    def returncode(self):
        process = self.process
        return process.returncode if process is not None else None
