"""Experimental Rust-DOS probe: pure checks, plus a real binary when supplied."""
import os
import struct
import subprocess
import sys
import time
from pathlib import Path

import pytest

from fdisbull.rust_dos_probe import (
    RustDOSProbe,
    RustDOSProbeError,
    parse_debug_server_line,
)


def test_parse_debug_server_line_accepts_only_loopback():
    assert parse_debug_server_line(
        '[DEBUG] Debug server listening on http://127.0.0.1:54321/') == 54321
    assert parse_debug_server_line(
        'Debug server listening on http://localhost:8086') == 8086
    assert parse_debug_server_line(
        'Debug server listening on http://0.0.0.0:8086/') is None
    assert parse_debug_server_line('Debug server listening on 127.0.0.1:8086') is None
    for port in ('0', '65536', '8999x'):
        assert parse_debug_server_line(
            f'Debug server listening on http://127.0.0.1:{port}/') is None


def test_probe_rejects_missing_binary(tmp_path):
    with pytest.raises(RustDOSProbeError):
        RustDOSProbe(tmp_path / 'missing-rust-dos', tmp_path)


@pytest.mark.parametrize('platform,desktop,driver', [
    ('linux', {}, 'dummy'),
    ('linux', {'DISPLAY': '', 'WAYLAND_DISPLAY': '', 'XDG_SESSION_TYPE': 'tty'}, 'dummy'),
    ('linux', {'DISPLAY': ':90'}, None),
    ('linux', {'WAYLAND_DISPLAY': 'wayland-0'}, None),
    ('linux', {'WAYLAND_SOCKET': '11'}, None),
    ('linux', {'XDG_SESSION_TYPE': 'wayland'}, None),
    ('darwin', {}, None),
    ('win32', {}, None),
])
def test_hidden_launch_selects_video_only_on_displayless_linux(platform, desktop, driver):
    from fdisbull.rust_dos_probe import _launch_environment
    parent = dict(desktop, PATH='/bin', SDL_VIDEO_DRIVER='inherited', SDL_RENDER_DRIVER='opengl',
                  SDL_AUDIODRIVER='pulse')
    unchanged = parent.copy()
    expected = dict(desktop, PATH='/bin')
    if driver:
        expected['SDL_VIDEO_DRIVER'] = driver
    assert _launch_environment(parent, platform) == expected
    assert parent == unchanged


@pytest.fixture
def local_probe(tmp_path, monkeypatch):
    server = Path(__file__).parent / 'fixtures' / 'rust_dos_probe_server.py'
    popen = subprocess.Popen
    probes = []

    def start(mode):
        def launch(arguments, **options):
            assert arguments[arguments.index('--debug-server') + 1] == '127.0.0.1:0'
            return popen([sys.executable, str(server), mode], **options)
        monkeypatch.setattr(subprocess, 'Popen', launch)
        probe = RustDOSProbe(sys.executable, tmp_path, boot_timeout=5)
        probes.append(probe)
        return probe.start()

    yield start
    for probe in probes:
        if probe.process is not None and probe.process.poll() is None:
            probe.process.kill()
            probe.process.wait(timeout=5)


def test_loopback_and_acknowledged_shutdown(local_probe, monkeypatch):
    monkeypatch.setenv('http_proxy', 'http://127.0.0.1:1')
    monkeypatch.setenv('no_proxy', '')
    probe = local_probe('normal')
    assert probe.wait_ready()['paused'] is False
    probe.close()
    assert probe.returncode == 0
    probe.close()
    with pytest.raises(RustDOSProbeError):
        probe.status()


def test_fast_forward_control(local_probe):
    probe = local_probe('normal')
    assert probe.set_fast_forward(True) == {'requested': True}
    assert probe.set_fast_forward(False) == {'requested': False}
    with pytest.raises(RustDOSProbeError):
        probe.set_fast_forward(1)
    probe.close()


def test_redirect_stays_at_original_endpoint(local_probe, tmp_path):
    probe = local_probe('redirect')
    with pytest.raises(RustDOSProbeError, match='302'):
        probe.status()
    assert not (tmp_path / 'redirect-followed').exists()
    probe.close()


@pytest.mark.parametrize(('mode', 'message'), [
    ('bad-ack', 'did not acknowledge'),
    ('error', 'HTTP 500'),
    ('crash', 'quit with exit code 23'),
    ('signal', 'quit with exit code'),
    ('hang', 'did not exit after acknowledging'),
])
def test_shutdown_failure_is_reported_after_reaping_child(local_probe, mode, message):
    probe = local_probe(mode)
    with pytest.raises(RustDOSProbeError, match=message):
        probe.close(timeout=0.5 if mode == 'hang' else 3)
    assert probe.returncode is not None
    if mode == 'crash':
        assert probe.returncode == 23
    elif mode in {'signal', 'hang'}:
        assert probe.returncode != 0


def test_child_already_exited_is_not_an_api_quit(local_probe):
    probe = local_probe('normal')
    probe.process.terminate()
    probe.process.wait(timeout=5)
    with pytest.raises(RustDOSProbeError):
        probe.close()


def test_readiness_deadline_bounds_slow_headers(local_probe):
    probe = local_probe('slow-headers')
    started = time.monotonic()
    with pytest.raises(RustDOSProbeError):
        probe.wait_ready(timeout=0.15)
    assert time.monotonic() - started < 1.5
    probe.close()


def test_real_rust_dos_hidden_boot_text_input_screenshot_and_quit(tmp_path):
    executable = os.environ.get('RUST_DOS_BIN')
    if not executable:
        pytest.skip('set RUST_DOS_BIN to a built rust-dos executable')
    game_dir = tmp_path / 'game'
    game_dir.mkdir()
    (game_dir / 'PROBE.BAT').write_bytes(
        b'@ECHO OFF\r\nECHO RUSTDOS_PROBE_OK\r\n')
    with RustDOSProbe(executable, game_dir, boot_timeout=45.0,
                      log_path=tmp_path / 'rust-dos.log') as probe:
        assert probe.base_url.startswith('http://127.0.0.1:')
        status = probe.wait_ready(45.0)
        assert status.get('paused') is False
        probe.wait_for_screen_text('C:\\', timeout=45.0)
        probe.type_text('PROBE.BAT\n', timeout=30.0)
        text = probe.wait_for_screen_text('RUSTDOS_PROBE_OK', timeout=30.0)
        assert 'RUSTDOS_PROBE_OK' in text
        png = probe.screenshot(timeout=30.0)
        assert png.startswith(b'\x89PNG\r\n\x1a\n')
        assert len(png) > 100
        width, height = struct.unpack('>II', png[16:24])
        assert (width, height) == (640, 400)
    assert probe.returncode == 0


@pytest.mark.parametrize("phase", ["connect", "timer", "peer"])
def test_step_request_deadline_preserves_dispatch_boundary(tmp_path, monkeypatch, phase):
    """Distinguish our own socket shutdown from an unsolicited disconnect."""
    from http.client import RemoteDisconnected
    from types import SimpleNamespace
    from unittest.mock import Mock
    from fdisbull import rust_dos_probe as transport

    probe = RustDOSProbe(sys.executable, tmp_path)
    probe.process = SimpleNamespace(poll=lambda: None)
    probe._port = 12345
    connection, timer = Mock(), Mock()
    monkeypatch.setattr(transport, "HTTPConnection", Mock(return_value=connection))
    now = [100.0]
    monkeypatch.setattr(transport, "time", SimpleNamespace(monotonic=lambda: now[0]))

    def connect():
        if phase == "connect":
            now[0] += 0.05

    def make_timer(delay, cancel):
        timer.expire = cancel
        return timer

    def respond():
        if phase == "timer":
            now[0] += 0.05
            timer.expire()
        raise RemoteDisconnected("Remote end closed connection without response")

    monkeypatch.setattr(transport, "threading", SimpleNamespace(Timer=make_timer))
    connection.connect.side_effect = connect
    connection.getresponse.side_effect = respond
    expected = {"connect": "timed out before dispatch", "timer": "timed out", "peer": "Remote end closed"}
    with probe.request_budget(100.020), pytest.raises(RustDOSProbeError, match=expected[phase]):
        probe.step(2, timeout=5, if_state_seq=7)
    assert connection.request.call_count == (phase != "connect")
    if phase == "timer":
        connection.sock.shutdown.assert_called_once()
    connection.close.assert_called_once()
    assert probe._request_deadline is None and not probe._closed


def test_absolute_timeout_interrupts_header_stream(local_probe):
    probe = local_probe('slow-headers')
    with pytest.raises(RustDOSProbeError, match='timed out'):
        probe.status(timeout=0.15)
    probe.close()
