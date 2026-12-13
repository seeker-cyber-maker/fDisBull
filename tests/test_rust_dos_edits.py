"""Guarded edits exercised on a two-byte, self-looping synthetic COM."""

import os

import pytest

from fdisbull.rust_dos_backend import RustDOSSession
from fdisbull.rust_dos_probe import RustDOSProbeError
from test_rust_dos_backend import FakeProject, local_session_fixture as local_session_fixture


def check_edits(session):
    before = session.registers()
    change = {"ax": {"expected": before["ax"], "value": "1234"},
              "di": {"expected": before["di"], "value": 0xABCD}}
    result = session.write_registers(change)
    assert result["after"]["ax"] == "1234"
    assert session.registers()["di"].upper() == "ABCD"
    with pytest.raises(ValueError, match="Expected register"):
        session.write_registers({"ax": {"expected": 0, "value": 1},
                                 "di": {"expected": "ABCD", "value": 0}})
    assert session.registers()["di"].upper() == "ABCD"

    with pytest.raises(ValueError, match="Expected memory"):
        session.write_memory("0100", "9090", expected_hex="0000")
    result = session.write_memory("0100", "90 90", expected_hex="EBFE")
    assert result["before_hex"] == "ebfe" and result["after_hex"] == "9090"
    runtime = {"space": "segmented", "segment": before["cs"], "offset": "0100"}
    assert session.memory(runtime, length=2)["hex"] == "9090"
    linear = {"space": "linear", "offset": hex(int(before["cs"], 16) * 16 + 0x100)}
    session.write_memory(linear, "EBFE", expected_hex="9090")
    assert session.memory(runtime, length=2)["hex"] == "ebfe"
    assert (session.game_dir / "LOOP.COM").read_bytes() == b"\xeb\xfe"


def test_checked_edits(local_session, monkeypatch):
    events = []
    monkeypatch.setattr(local_session, "_event", lambda op, evidence: events.append(op))
    check_edits(local_session)
    assert events == ["write-registers", "write-memory", "write-memory"]


def test_refuse_invalid_edits(local_session):
    for edits in ({}, {"ip": {"expected": "0100", "value": 0}}, {"ax": 1},
                  {"ax": {"expected": True, "value": 2}},
                  {"di": {"expected": "0000", "value": 65536}}):
        with pytest.raises(ValueError):
            local_session.write_registers(edits)
    for addr, data, expected in (("0100", "", ""), ("0100", "11", "00ff"),
                                 ("lin:0x9ffff", "1122", "0000"), ("lin:0", "00", "00"),
                                 ("0100", "00" * 65537, "00" * 65537)):
        with pytest.raises(ValueError):
            local_session.write_memory(addr, data, expected_hex=expected)
    local_session.probe.resume()
    with pytest.raises(ValueError, match="paused"):
        local_session.write_registers({"ax": {"expected": "0000", "value": 1}})


def test_memory_readback_failure_closes_session(local_session, monkeypatch):
    monkeypatch.setattr(local_session, "memory", lambda *a, **kw: {"hex": "ffff"})
    with pytest.raises(RustDOSProbeError, match="readback"):
        local_session.write_memory("0100", "9090", expected_hex="ebfe")
    assert local_session.closed


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="set RUST_DOS_BIN")
def test_native_checked_edits(tmp_path):
    (tmp_path / "LOOP.COM").write_bytes(b"\xeb\xfe")
    with RustDOSSession(FakeProject(tmp_path), os.environ["RUST_DOS_BIN"], tmp_path,
                        boot_timeout_ms=45000) as session:
        check_edits(session)


def test_stale_pause_refuses_edit_and_keeps_session(local_session, monkeypatch):
    probe = local_session.probe
    write = probe.write_registers

    def race(values, *, state_seq):
        probe.resume()
        probe.pause()
        return write(values, state_seq=state_seq)

    monkeypatch.setattr(probe, "write_registers", race)
    with pytest.raises(ValueError, match="Paused state changed"):
        local_session.write_registers({"ax": {"expected": "0000", "value": 1}})
    assert local_session.registers()["ax"] == "0000"
