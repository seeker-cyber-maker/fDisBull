"""Bounded HTTP client for the Rust-DOS debug server.

It starts an explicitly supplied Rust-DOS executable hidden, on a loopback
debug-server port, and exposes the operations the fDisBull session adapter
needs: status, registers, memory, breakpoints/watchpoints, keyboard and mouse
input, screenshots, trace, state files and clean shutdown.

Rust-DOS's debug server is unauthenticated and local-only; every URL built
here is forced to 127.0.0.1. The caller owns the executable and the game
directory; the probe never downloads or builds Rust-DOS.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import select
import socket
import subprocess
import sys
import threading
import tempfile
import time
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from urllib.parse import quote

DEBUG_SERVER_LINE = re.compile(
    r'Debug server listening on http://(?:127\.0\.0\.1|localhost):([0-9]{1,5})/?\s*$')
MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_SCREENSHOT_BYTES = 16 * 1024 * 1024
MAX_LOG_LINES = 200
_NATIVE_ACTIONS = {
    'step_fetch': 'step_fetch_accumulator_v1',
    'step_data': 'step_data_moffs_v1',
    'run_data': 'run_data_range_v1',
    'next_draw': 'next_draw',
    'next_retrace': 'next_retrace_v1',
    'next_render': 'next_render_v1',
    'frame_tap': 'frame_tap_v1',
    'fast_resume': 'deterministic_fast_resume',
    'sample_context': 'ordinary_sample_v1',
    'near_frame': 'near_frame_v1',
}


class RustDOSProbeError(ValueError):
    """The probe could not start, reach or drive Rust-DOS."""


class RustDOSStateConflict(RustDOSProbeError):
    """A strict state load was refused without changing the machine."""


class RustDOSEditConflict(RustDOSProbeError):
    """A guarded request returned 409. Verify the stop before continuing."""


class RustDOSNearRefusal(RustDOSEditConflict):
    """The server identified a rejected, read-only frame preparation."""

    def __init__(self, detail):
        self.detail = detail
        super().__init__(f"Rust-DOS declined {detail['action']} before execution: {detail['error']}")


def _near_conflict(payload, expected, header, request, body):
    """Older servers and unverified 409s still require recovery."""
    unknown = RustDOSEditConflict('POST /api/control/near_frame rejected the state precondition')

    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate field in frame receipt")
        return result

    try:
        detail = json.loads(body, object_pairs_hook=unique)
    except (UnicodeError, ValueError, RecursionError):
        return unknown
    fields = {'req', 'state_seq', 'stop_seq', 'error', 'precondition', 'started', 'action', 'instance'}
    if (type(detail) is not dict or set(detail) != fields or header != str(expected)
            or type(payload) is not dict or type(payload.get('action')) is not dict
            or detail['precondition'] != 'near_frame' or detail['started'] is not False
            or not _valid_instance(detail['instance']) or detail['instance'] != payload.get('instance')
            or detail['action'] not in ('invoke', 'replay') or detail['action'] != payload['action'].get('op')
            or any(type(detail[k]) is not int or not 0 <= detail[k] < 2**64
                   for k in ('req', 'state_seq', 'stop_seq'))
            or detail['state_seq'] != expected or request != str(detail['req'])
            or not isinstance(detail['error'], str) or not detail['error']):
        return unknown
    return RustDOSNearRefusal(detail)


def _valid_instance(value):
    return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{16}', value) is not None


def parse_debug_server_line(line):
    """Return the loopback port from a Rust-DOS debug-server line, or None."""
    match = DEBUG_SERVER_LINE.search(line or '')
    if match:
        port = int(match.group(1))
        if 0 < port <= 65535:
            return port
    return None


def _launch_environment(parent, platform):
    """Keep desktop selection automatic and headless Linux independent of host SDL options."""
    env = {key: value for key, value in parent.items() if not key.startswith('SDL_')}
    # Even --hidden initializes video. A Linux guest without a display
    # needs a driver explicitly. The dummy driver supports software VGA.
    if (platform == 'linux' and not any(env.get(k) for k in ('DISPLAY', 'WAYLAND_DISPLAY', 'WAYLAND_SOCKET'))
            and env.get('XDG_SESSION_TYPE') != 'wayland'):
        env['SDL_VIDEO_DRIVER'] = 'dummy'
    return env


class RustDOSProbe:
    def __init__(self, executable, game_dir, *, boot_timeout=30.0,
                 log_path=None, deterministic=False, real_mode=False, launch_fast_ms=None,
                 startup_directory=()):
        if type(deterministic) is not bool:
            raise RustDOSProbeError('deterministic must be boolean')
        self.deterministic = deterministic
        if type(real_mode) is not bool:
            raise RustDOSProbeError('real_mode must be boolean')
        self.real_mode = real_mode
        if launch_fast_ms is not None:
            if not deterministic:
                raise RustDOSProbeError('launch_fast_ms requires deterministic=True')
            if type(launch_fast_ms) is not int or not 1 <= launch_fast_ms <= 600000:
                raise RustDOSProbeError('launch_fast_ms must be an integer from 1 to 600000')
        self._launch_fast_ms = launch_fast_ms
        if startup_directory and launch_fast_ms is not None:
            raise RustDOSProbeError('A profile worker inherits its directory from the loaded state')
        self._startup_directory = tuple(startup_directory)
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
        self._http_lock = threading.Lock()
        self._idle_connection = None
        self._closing = False
        self._budgets = threading.local()
        self.before_mutation = None
        self._session_directory = None
        self.capabilities = {'real_mode_requested': real_mode}
        self.native_features = frozenset()
        self.native_instance = None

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
        fast = self._launch_fast_ms is not None
        private = self.real_mode or fast or bool(self._startup_directory)
        if self.log_path is None or private:
            self._session_directory = tempfile.TemporaryDirectory(prefix='fdisbull-rust-dos-')
        config_args = ['--no-config']
        if private:
            # Stock Rust-DOS prints a shortened absolute config path on the
            # guest screen. A content-addressed parent gives the banner a
            # stable suffix while each process still owns a private tree.
            settings = ('[emulator]\n' + ('ems=false\n' if self.real_mode else '')
                        + ('[autoexec]\ncd \\' + '\\'.join(self._startup_directory) + '\n'
                           if self._startup_directory else '')).encode('ascii')
            root = Path(self._session_directory.name).resolve() / hashlib.sha256(settings).hexdigest()
            config = root / ('rust-dos.conf' if fast else 'real.conf')
            if self.game_dir in config.parents:
                self._session_directory.cleanup()
                raise RustDOSProbeError('Private configuration requires a temporary directory outside game_dir')
            config_args = ['--config', str(config)]
            if fast:
                config_args.extend(['--game', 'fast'])
        arguments = [
            str(self.executable), '--hidden', '--mute', *config_args,
            '--debug-server', '127.0.0.1:0', '-d', str(self.game_dir),
        ]
        environment = _launch_environment(os.environ, sys.platform)
        if 'SDL_VIDEO_DRIVER' in environment:
            self.capabilities['requested_sdl_video_driver'] = environment['SDL_VIDEO_DRIVER']
        arguments.extend(['--audio-output', 'null'])
        if self.deterministic:
            arguments.extend(['--deterministic', '--cycles', '10000',
                              '--start-time', '1995-04-11 12:34:56'])
        if self.log_path is None:
            self.log_path = Path(self._session_directory.name) / 'session.log'
        arguments.extend(['--log', str(self.log_path)])
        try:
            if private:
                root.mkdir()
                config.write_bytes(settings)
            if fast:
                # A label is inert at the DOS prompt. The bounded WAIT input
                # keeps launch pacing active without injecting guest keys.
                games = root / 'games'
                games.mkdir()
                (games / 'fast.conf').write_text(
                    f'[game]\nname=fast\ninput=(WAIT:{self._launch_fast_ms})\n[autoexec]\n:fast\n',
                    encoding='ascii')
            self.process = subprocess.Popen(
                arguments, cwd=str(self.game_dir), env=environment,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT)
        except OSError as error:
            if self._session_directory is not None:
                self._session_directory.cleanup()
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

    @property
    def _request_deadline(self):
        return getattr(self._budgets, 'deadline', None)

    @contextmanager
    def request_budget(self, deadline):
        previous = self._request_deadline
        self._budgets.deadline = deadline
        try:
            yield
        finally:
            self._budgets.deadline = previous

    def _take_connection(self, quitting):
        # One idle HTTP/1.1 connection per owned process. Never hold the
        # cache lock across I/O. A pause must be able to interrupt a wait.
        with self._http_lock:
            if self._closed or (self._closing and not quitting):
                raise RustDOSProbeError('Debug server is shutting down')
            idle = self._idle_connection
            self._idle_connection = None
        if idle is not None:
            sock = idle.sock
            try:
                # Readable before sending means EOF or unexpected input.
                # This is the only point where a stale socket is replaced.
                if (sock is not None and idle.port == self._port
                        and not select.select([sock], [], [], 0)[0]):
                    return idle
            except (OSError, ValueError):
                pass
            idle.close()
        return None

    def _release_connection(self, connection, reusable):
        if reusable and connection.sock is not None:
            with self._http_lock:
                if not self._closed and not self._closing and self._idle_connection is None:
                    self._idle_connection = connection
                    return
        connection.close()

    def _request(self, method, path, payload=None, *, timeout=10.0,
                 limit=MAX_JSON_BYTES, accept=(200,), if_state_seq=None, rgb_size=None):
        if self.base_url is None or self.process.poll() is not None:
            raise RustDOSProbeError('Debug server is not available')
        if self._closing and path != '/api/control/quit':
            raise RustDOSProbeError('Debug server is shutting down')
        if not math.isfinite(timeout) or timeout <= 0:
            raise RustDOSProbeError('Request timeout must be positive and finite')
        accepted = (200,) if accept is None else tuple(accept)
        if not accepted or any(type(code) is not int or code < 100 or code > 599
                               for code in accepted):
            raise RustDOSProbeError('Expected valid accepted HTTP status codes')
        data = None
        headers = {}
        if if_state_seq is not None:
            if type(if_state_seq) is not int or not 0 <= if_state_seq < 2**64:
                raise RustDOSProbeError('Invalid Rust-DOS state sequence')
            headers['If-State-Seq'] = str(if_state_seq)
        if payload is not None:
            data = json.dumps(payload, separators=(',', ':')).encode()
            headers['content-type'] = 'application/json'

        # HTTPConnection connects directly and returns redirects to the caller.
        # An inactivity timeout alone lets a trickle of header bytes delay a poll
        # forever. Interrupt this connection when its entire request budget ends.
        deadline = time.monotonic() + timeout
        if self._request_deadline is not None and path != '/api/control/quit':
            deadline = min(deadline, self._request_deadline)
            timeout = deadline - time.monotonic()
            if timeout <= 0:
                raise RustDOSProbeError('Rust-DOS script deadline expired before dispatch')
        # Invalidate live history before dispatch, even if the reply is lost.
        if (self.before_mutation is not None and path != '/api/control/quit'
                and (method != 'GET' or path.startswith('/api/screenshot'))):
            self.before_mutation(f'{method} {path}')
        quitting = path == '/api/control/quit'
        if quitting:
            headers['Connection'] = 'close'
        connection = self._take_connection(quitting)
        reusable = interrupted = False
        timer = None
        try:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RustDOSProbeError(f'{method} {path} timed out before dispatch')
            if connection is None:
                connection = HTTPConnection('127.0.0.1', self._port, timeout=remaining)
                connection.connect()
                # A lost response might follow a successful mutation. Never
                # reconnect within this request or send the operation twice.
                connection.auto_open = 0
            sock = connection.sock

            def interrupt_read():
                nonlocal interrupted
                # Distinguish an absolute deadline from a peer disconnect.
                interrupted = True
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RustDOSProbeError(f'{method} {path} timed out before dispatch')
            sock.settimeout(remaining)
            alarm = threading.Timer(remaining, interrupt_read)
            alarm.daemon = True
            alarm.start()
            timer = alarm
            if interrupted or time.monotonic() >= deadline:
                raise RustDOSProbeError(f'{method} {path} timed out before dispatch')
            if self._closed or (self._closing and not quitting):
                raise RustDOSProbeError('Debug server is shutting down')
            connection.request(method, path, body=data, headers=headers)
            with connection.getresponse() as response:
                if interrupted or time.monotonic() >= deadline:
                    raise RustDOSProbeError(f'{method} {path} timed out')
                conflict = response.status == 409 and if_state_seq is not None
                if conflict:
                    if (method != 'POST' or path != '/api/control/near_frame'
                            or 'near_refusal_v1' not in self.native_features):
                        raise RustDOSEditConflict(f'{method} {path} rejected the state precondition')
                    limit = min(limit, 4096)
                elif response.status not in accepted:
                    raise RustDOSProbeError(f'{method} {path} failed: HTTP {response.status}')
                if rgb_size is not None:
                    width, height = rgb_size
                    expected = {"X-Width": str(width), "X-Height": str(height),
                                "X-Pixel-Format": "RGB24", "X-Debug-State-Seq": str(if_state_seq)}
                    if any(response.getheader(key) != value for key, value in expected.items()):
                        raise RustDOSProbeError("Rust-DOS returned inconsistent RGB frame headers")
                body = response.read(limit + 1)
                if time.monotonic() >= deadline:
                    raise RustDOSProbeError(f'{method} {path} timed out')
                if len(body) > limit:
                    raise RustDOSProbeError(f'{method} {path} exceeded its byte budget')
                if response.length:
                    raise RustDOSProbeError(f'{method} {path} returned an incomplete body')
                if conflict:
                    header = response.getheader('X-Debug-State-Seq')
                    raise _near_conflict(payload, if_state_seq, header, response.getheader('X-Debug-Req'), body)
                complete = (response.version == 11 and not response.will_close and response.isclosed()
                            and (response.length == 0 or response.chunked))
            reusable = complete and not quitting
            return body
        except (HTTPException, OSError) as error:
            if interrupted or isinstance(error, TimeoutError):
                raise RustDOSProbeError(f'{method} {path} timed out') from None
            raise RustDOSProbeError(f'{method} {path} failed: {error}') from None
        finally:
            # cancel() alone cannot stop an already executing callback.
            # Retire it before making the socket available to a later call.
            if timer is not None:
                timer.cancel()
                timer.join()
            if connection is not None:
                self._release_connection(connection, reusable and not interrupted)

    def _json_request(self, method, path, payload=None, *, timeout, accept=(200,), if_state_seq=None,
                      limit=MAX_JSON_BYTES):
        options = {} if if_state_seq is None else {'if_state_seq': if_state_seq}
        raw = self._request(method, path, payload, timeout=timeout, accept=accept, limit=limit, **options)
        try:
            data = json.loads(raw)
        except (UnicodeError, ValueError) as error:
            raise RustDOSProbeError(f'{method} {path} returned invalid JSON: {error}') from None
        if not isinstance(data, dict):
            raise RustDOSProbeError(f'{method} {path} returned an invalid JSON object')
        if data.get('ok') is False:
            raise RustDOSProbeError(f'{method} {path} was refused by Rust-DOS')
        return data

    def status(self, *, timeout=10.0):
        data = self._json_request('GET', '/api/status', timeout=timeout)
        # Sequence numbers are local to one process. A fresh server can
        # reuse the same counts without owning the program we started.
        if self.native_features and (not _valid_instance(self.native_instance)
                                     or data.get('instance') != self.native_instance):
            raise RustDOSProbeError('Rust-DOS instance changed after native negotiation')
        return data

    def negotiate_native(self, *, timeout):
        """Opt in once, before program launch. Stock servers need no extra calls."""
        self.native_features = frozenset()
        self.native_instance = None
        version = self._json_request('GET', '/api/version', timeout=timeout)
        features = version.get('features')
        instance = version.get('instance')
        if (version.get('name') != 'rust-dos' or type(version.get('api_version')) is not int
                or version['api_version'] != 1 or not _valid_instance(instance)
                or not isinstance(features, list)
                or not all(isinstance(f, str) and f for f in features)
                or not {'ops', 'if_state_seq'}.issubset(features)):
            raise RustDOSProbeError('Invalid Rust-DOS native extension handshake')
        offered = frozenset(_NATIVE_ACTIONS.values()).intersection(features)
        if 'near_frame_v1' in offered and 'near_refusal_v1' in features:
            offered = offered.union({'near_refusal_v1'})
        if {'near_frame_v1', 'ordinary_sample_v1'} <= offered and 'near_sample_v1' in features:
            offered = offered.union({'near_sample_v1'})
        if 'next_retrace_v1' not in offered:
            offered = offered.difference(('next_render_v1',))
        if 'step_fetch_accumulator_v1' in offered:
            extensions = {'step_fetch_mov_imm_v1', 'step_fetch_integer_v1', 'step_fetch_store_v1',
                          'step_fetch_alu_imm_v1', 'step_fetch_reg_v1',
                          'step_fetch_carry_v1', 'step_fetch_logic_v1'}
            offered = offered.union(extensions.intersection(features))
        if 'run_data_range_v1' in offered:
            ranges = {'run_data_multi_v1', 'run_data_rep_group_v1', 'run_data_addr32_v1',
                      'run_data_far16_v1', 'run_data_index32_v1'}
            offered = offered.union(ranges.intersection(features))
        if not offered:
            raise RustDOSProbeError('This Rust-DOS build offers no supported native extensions')
        if 'kbc_delivery_v1' in features:
            offered = offered.union({'kbc_delivery_v1'})
        self.native_instance = instance
        self.native_features = offered
        return offered

    def native_control(self, action, payload, *, if_state_seq, timeout):
        """Issue exactly one guarded, negotiated control. Never retry a lost reply."""
        if not isinstance(action, str) or _NATIVE_ACTIONS.get(action) not in self.native_features:
            raise RustDOSProbeError('Rust-DOS native control was not negotiated')
        if type(if_state_seq) is not int or not 0 <= if_state_seq < 2**64:
            raise RustDOSProbeError('Invalid Rust-DOS native state sequence')
        if not isinstance(payload, dict):
            raise RustDOSProbeError('Expected a native control payload')
        if action == 'run_data' and 'also' in payload and (
                'run_data_multi_v1' not in self.native_features or 'rep_group' in payload
                or not isinstance(payload['also'], list) or not 1 <= len(payload['also']) <= 31):
            raise RustDOSProbeError('Native data range sets require negotiated support and 2..32 points')
        if action == 'run_data' and 'rep_group' in payload and (
                'run_data_rep_group_v1' not in self.native_features or type(payload['rep_group']) is not int
                or not 1 <= payload['rep_group'] <= 4096):
            raise RustDOSProbeError('Native REP groups require negotiated support and 1..4096 iterations')
        if action == 'frame_tap' and (not self.deterministic or type(payload.get('frame_start')) is not bool
                                     or not isinstance(payload.get('events'), list) or len(payload['events']) != 2):
            raise RustDOSProbeError('Expected a deterministic paired frame tap')
        if action == 'near_frame':
            if (set(payload) != {'instance', 'action'} or not _valid_instance(self.native_instance)
                    or payload['instance'] != self.native_instance or type(payload['action']) is not dict
                    or payload['action'].get('op') not in ('remember', 'invoke', 'replay', 'returned', 'restore')):
                raise RustDOSProbeError('Near frame needs a verified instance and a known action')
        if action == 'sample_context' and (
                self.deterministic is not False or set(payload) != {'guest_ms', 'instance'}
                or type(payload['guest_ms']) is not int or not 1 <= payload['guest_ms'] <= 100
                or not _valid_instance(self.native_instance) or payload['instance'] != self.native_instance):
            raise RustDOSProbeError('Ordinary samples need a negotiated instance and 1..100 guest ms')
        if action in ('next_draw', 'next_retrace', 'next_render', 'fast_resume'):
            if (not self.deterministic or set(payload) != {'until_ms'}
                    or type(payload['until_ms']) is not int or not 0 < payload['until_ms'] < 2**64):
                raise RustDOSProbeError('Native resume requires a deterministic guest deadline')
        return self._json_request('POST', '/api/control/' + action, payload,
                                  if_state_seq=if_state_seq, timeout=timeout, accept=(200, 202))

    def frames(self, *, after, timeout=10.0):
        """Read native frame history following an unsigned frame count."""
        if type(after) is not int or not 0 <= after < 2**64:
            raise RustDOSProbeError('frames after must be an unsigned 64-bit integer')
        return self._json_request('GET', f'/api/frames?after={after}', timeout=timeout)

    def screen_text(self, *, timeout=10.0):
        return self._request('GET', '/api/screen/text?format=text',
                             timeout=timeout).decode('utf-8', 'replace')

    def type_text(self, text, *, timeout=30.0):
        if not isinstance(text, str) or not text:
            raise RustDOSProbeError('type_text needs non-empty text')
        return self._json_request('POST', '/api/input/type', {'text': text},
                                  timeout=timeout, accept=(200, 202))

    def set_fast_forward(self, on, *, timeout=10.0):
        """Set the debug server's fast-forward source on or off."""
        if not isinstance(on, bool):
            raise RustDOSProbeError('set_fast_forward needs a boolean')
        return self._json_request(
            'POST', '/api/control/fast_forward', {'on': on}, timeout=timeout)

    def screenshot(self, *, timeout=30.0):
        return self._request('GET', '/api/screenshot', timeout=timeout,
                             limit=MAX_SCREENSHOT_BYTES)

    def completed_render_rgb(self, *, op, state_seq, size, timeout=10.0):
        if (not self.deterministic or 'next_render_v1' not in self.native_features
                or type(op) is not int or not 0 < op < 2**64
                or type(state_seq) is not int or not 0 < state_seq < 2**64):
            raise RustDOSProbeError('Expected a negotiated render operation and paused revision')
        return self._request('GET', f'/api/completed_render?op={op}', timeout=timeout,
                             if_state_seq=state_seq, limit=MAX_SCREENSHOT_BYTES, rgb_size=size)

    def frame_rgb(self, *, state_seq, size, timeout=10.0):
        return self._request('GET', '/api/screenshot?format=raw', timeout=timeout,
                             if_state_seq=state_seq, limit=MAX_SCREENSHOT_BYTES, rgb_size=size)

    def registers(self, *, timeout=10.0):
        return self._json_request('GET', '/api/registers', timeout=timeout)

    def memory(self, address, *, length=16, timeout=10.0):
        if not isinstance(address, str) or not address or any(c in address for c in '\r\n\0&?'):
            raise RustDOSProbeError('memory needs a simple address string')
        if type(length) is not int or not 1 <= length <= 65536:
            raise RustDOSProbeError('memory length must be between 1 and 65536')
        return self._json_request(
            'GET', f'/api/memory?addr={address}&len={length}&format=base64',
            timeout=timeout)

    def write_memory(self, address, data_hex, *, expected_hex, state_seq, timeout=10.0):
        if state_seq is None:
            raise RustDOSProbeError('Memory edits require a state sequence')
        return self._json_request(
            'PUT', '/api/memory',
            {'addr': address, 'hex': data_hex, 'expect': expected_hex},
            if_state_seq=state_seq, timeout=timeout)

    def write_registers(self, values, *, state_seq, timeout=10.0):
        if state_seq is None:
            raise RustDOSProbeError('Register edits require a state sequence')
        return self._json_request(
            'PUT', '/api/registers', values,
            if_state_seq=state_seq, timeout=timeout)

    def breakpoints(self, *, timeout=10.0):
        return self._json_request('GET', '/api/breakpoints', timeout=timeout)

    def clear_breakpoints(self, *, timeout=10.0):
        return self._json_request('DELETE', '/api/breakpoints', {},
                                  timeout=timeout)

    def wait_for_pause(self, *, timeout=30.0, interval=0.05):
        if not math.isfinite(timeout) or timeout < 0:
            raise RustDOSProbeError('Pause timeout must be finite and non-negative')
        if not math.isfinite(interval) or interval <= 0:
            raise RustDOSProbeError('Pause polling interval must be positive')
        deadline = time.monotonic() + timeout
        last = None
        while (remaining := deadline - time.monotonic()) > 0:
            if self.base_url is None or self.process.poll() is not None:
                raise RustDOSProbeError('Rust-DOS is not running: ' + self.tail())
            last = self.status(timeout=min(2.0, remaining))
            if last.get('paused') is True or last.get('stop'):
                return last
            time.sleep(min(interval, max(0, deadline - time.monotonic())))
        raise RustDOSProbeError(
            'Rust-DOS did not stop: ' + json.dumps(last)[:1000])

    def start_program(self, command, *, arguments=(), timeout=30.0):
        """Require a DOS entry stop for this command, then observe program exits."""
        if (not isinstance(command, str) or not command.strip()
                or any(c in command for c in '\r\n\0')):
            raise RustDOSProbeError('start_program needs a simple command')
        if not math.isfinite(timeout) or timeout <= 0:
            raise RustDOSProbeError('Start timeout must be positive and finite')
        deadline = time.monotonic() + timeout

        def remaining():
            budget = deadline - time.monotonic()
            if budget <= 0:
                raise RustDOSProbeError('Rust-DOS program startup timed out')
            return budget

        if not self.deterministic:
            self.wait_for_screen_text('C:\\', timeout=remaining())
        # The boot screen can show the prompt before the startup batch has
        # finished. Queue once on our fresh process and check the operation
        # at entry, instead of resending a possibly accepted command.
        reply = self._json_request(
            'POST', '/api/control/run',
            {'command': ' '.join((command, *arguments)), 'stop_at_entry': True, 'wait': False, 'queue': True},
            timeout=min(5.0, remaining()), accept=(200, 202))
        if reply.get('ok') is not True:
            raise RustDOSProbeError('Rust-DOS did not accept the start command')
        status = self.wait_for_pause(timeout=remaining())
        stop = status.get('stop') or {}
        if status.get('paused') is not True or stop.get('reason') != 'program_start':
            raise RustDOSProbeError('Rust-DOS did not stop at program entry')
        name = (stop.get('program') or {}).get('name') or status.get('program')
        if not isinstance(name, str) or name.casefold() != command.casefold():
            raise RustDOSProbeError('Rust-DOS stopped in a different program')
        if reply.get('op') is not None and stop.get('op') != reply['op']:
            raise RustDOSProbeError('Rust-DOS entry stop belongs to another operation')
        if self.real_mode:
            raw = self.registers(timeout=remaining())
            system = raw.get('system') or {}
            if (status.get('cpu_mode') != 'real' or system.get('mode') != 'real'
                    or system.get('code32') is not False
                    or any(type(status.get(k)) is not int or raw.get(k) != status[k]
                           for k in ('state_seq', 'stop_seq'))):
                raise RustDOSProbeError('Rust-DOS did not confirm real mode at program entry')
        self.arm_exit_stop(timeout=min(5.0, remaining()))
        self.capabilities['timing'] = {
            'guest_clock': type((status.get('activity') or {}).get('emulated_ns')) is int,
            'fast_forward': False,
        }
        return status

    def arm_exit_stop(self, *, timeout=5.0):
        armed = self._json_request('POST', '/api/breakpoints', {'program_exit': True},
                                   timeout=timeout)
        if armed.get('program_exit') is not True:
            raise RustDOSProbeError('Rust-DOS did not enable program exit stops')

    def resume(self, *, timeout=10.0):
        return self._json_request(
            'POST', '/api/control/resume', {'wait': False},
            timeout=timeout, accept=(200, 202))

    def pause(self, *, timeout=10.0):
        return self._json_request('POST', '/api/control/pause', {},
                                  timeout=timeout)

    def step(self, count=1, *, timeout=30.0, if_state_seq=None):
        if type(count) is not int or count < 1:
            raise RustDOSProbeError('step count must be a positive integer')
        return self._json_request(
            'POST', '/api/control/step',
            {'count': count, 'timeout_ms': max(1, int(timeout * 1000))},
            timeout=timeout, if_state_seq=if_state_seq)

    def step_over(self, *, timeout, if_state_seq):
        """One guarded operation. A timeout may leave the program running."""
        if (type(timeout) not in (float, int) or not math.isfinite(timeout) or timeout <= 0
                or type(if_state_seq) is not int or not 0 <= if_state_seq < 2**64):
            raise RustDOSProbeError("Step over needs a positive timeout and an observed state sequence")
        return self._json_request("POST", "/api/control/step_over",
                                  {"timeout_ms": max(1, int(timeout * 1000))},
                                  timeout=timeout, if_state_seq=if_state_seq)

    def add_breakpoint(self, addr, *, once=False, timeout=10.0, if_state_seq=None):
        if not isinstance(addr, str) or not addr.strip():
            raise RustDOSProbeError('breakpoint needs an address')
        return self._json_request(
            'POST', '/api/breakpoints', {'addr': addr, 'once': bool(once)},
            timeout=timeout, if_state_seq=if_state_seq)

    def remove_breakpoint(self, addr=None, *, timeout=10.0):
        path = '/api/breakpoints'
        if addr is not None:
            if not isinstance(addr, str) or not addr:
                raise RustDOSProbeError('breakpoint removal needs an address')
            path += '?addr=' + quote(addr, safe='')
        return self._json_request('DELETE', path, {}, timeout=timeout)

    def watchpoints(self, *, timeout=10.0):
        return self._json_request('GET', '/api/watchpoints', timeout=timeout)

    def add_watchpoint(self, addr, *, length=1, timeout=10.0):
        if not isinstance(addr, str) or not addr.strip():
            raise RustDOSProbeError('watchpoint needs an address')
        if type(length) is not int or length not in (1, 2, 4):
            raise RustDOSProbeError('watchpoint length must be 1, 2 or 4')
        return self._json_request(
            'POST', '/api/watchpoints', {'addr': addr, 'len': length},
            timeout=timeout)

    def remove_watchpoint(self, addr=None, *, timeout=10.0):
        path = '/api/watchpoints'
        if addr is not None:
            if not isinstance(addr, str) or not addr:
                raise RustDOSProbeError('watchpoint removal needs an address')
            path += '?addr=' + quote(addr, safe='')
        return self._json_request('DELETE', path, {}, timeout=timeout)

    def key(self, key, *, action='press', modifiers=(), hold_ms=40,
            timeout=10.0):
        if action not in ('press', 'down', 'up'):
            raise RustDOSProbeError('key action must be press, down or up')
        payload = {'key': key, 'action': action, 'mods': list(modifiers)}
        if hold_ms is not None:
            payload['hold_ms'] = hold_ms
        return self._json_request(
            'POST', '/api/input/key', payload, timeout=timeout,
            accept=(200, 202))

    def mouse(self, x, y, *, action='click', button='left', hold_ms=80, state_seq=None,
              timeout=10.0):
        if action not in ('move', 'click', 'down', 'up'):
            raise RustDOSProbeError('mouse action must be move, click, down or up')
        payload = {'action': action, 'button': button, 'hold_ms': hold_ms}
        if x is not None or y is not None:
            payload.update(x=x, y=y, coords='screen')
            # Match the DOSBox-X move and press at one input point.
            # A default 50 ms hover can swallow a quick down/up pair.
            if self.deterministic and action in ('click', 'down'):
                payload['settle_ms'] = 0
        return self._json_request(
            'POST', '/api/input/mouse', payload, timeout=timeout, if_state_seq=state_seq,
            accept=(200, 202))

    def save_state(self, path, *, timeout=30.0, if_state_seq=None):
        return self._json_request(
            'POST', '/api/state/save',
            {'path': str(path), 'strict_match': self.deterministic, 'check_files': True},
            timeout=timeout, if_state_seq=if_state_seq)

    def load_state(self, path, *, strict_match=True, timeout=30.0, if_state_seq=None):
        reply = self._json_request(
            'POST', '/api/state/load',
            {'path': str(path), 'strict_match': bool(strict_match),
             'check_files': True},
            timeout=timeout, accept=(200, 409), if_state_seq=if_state_seq)
        if reply.get('loaded') is False and reply.get('unchanged') is True:
            differences = reply.get('differences')
            detail = str(differences[0])[:512] if isinstance(differences, list) and differences else 'identity mismatch'
            raise RustDOSStateConflict(f'Rust-DOS checkpoint refused, machine unchanged: {detail}')
        if reply.get('loaded') != str(path) or reply.get('unchecked') or reply.get('error'):
            raise RustDOSProbeError('Rust-DOS did not confirm a checked checkpoint restore')
        return reply

    def trace_start(self, *, count=512, timeout=10.0):
        return self._json_request(
            'POST', '/api/trace', {'count': count, 'clear': True},
            timeout=timeout)

    def trace_stop(self, *, timeout=10.0):
        return self._json_request(
            'POST', '/api/trace', {'count': 0}, timeout=timeout)

    def trace_query(self, *, last_n=512, timeout=10.0):
        return self._json_request(
            'GET', f'/api/trace?format=json&last_n={int(last_n)}',
            timeout=timeout, limit=12 * 1024 * 1024)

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
            except RustDOSProbeError as error:
                last = str(error)
            else:
                if self.deterministic:
                    clock = last.get('deterministic') or {}
                    if (last.get('paused') is not True or (last.get('stop') or {}).get('reason') != 'startup'
                            or clock.get('start_time') != '1995-04-11 12:34:56'
                            or clock.get('input_tick_ms') != 10 or last.get('cycles_per_ms') != 10000):
                        raise RustDOSProbeError('Rust-DOS did not confirm the deterministic startup profile')
                    return last
                if last.get('paused') is False:
                    return last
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
        with self._http_lock:
            self._closed = True
            idle = self._idle_connection
            self._idle_connection = None
        process = self.process
        try:
            if idle is not None:
                try:
                    idle.close()
                except OSError:
                    # A failed socket close must not prevent child cleanup.
                    pass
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
            if self._session_directory is not None:
                self._session_directory.cleanup()

    def close(self, *, timeout=10.0):
        """Require an acknowledged debug-server quit and a normal child exit."""
        with self._http_lock:
            if self.process is None or self._closed:
                return
            if self._closing:
                raise RustDOSProbeError('Rust-DOS shutdown is already in progress')
            self._closing = True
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
