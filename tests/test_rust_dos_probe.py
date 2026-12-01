"""Experimental Rust-DOS probe: pure checks, plus a real binary when supplied."""
import os
import struct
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


def test_probe_rejects_missing_binary(tmp_path):
    with pytest.raises(RustDOSProbeError):
        RustDOSProbe(tmp_path / 'missing-rust-dos', tmp_path)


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
    assert probe.returncode is not None
