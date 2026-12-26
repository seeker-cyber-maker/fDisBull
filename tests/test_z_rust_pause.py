"""A protected Rust-DOS pause with distinct journal and current state."""
from copy import deepcopy
from unittest.mock import Mock

import pytest

from fdisbull.rust_dos_backend import RustDOSSession
from fdisbull.rust_dos_probe import RustDOSProbeError
from fdisbull.z_rust_pause import observe, read_at


@pytest.fixture
def guest():
    session = object.__new__(RustDOSSession)
    session.closed = False
    session.run_id = "one"
    probe = session.probe = Mock()
    seq = dict(state_seq=34, stop_seq=30)
    probe.status.return_value = dict(
        seq, program="DEMO.COM", paused=True, quiescent=True, op=None, input_queue=0,
        instance="ab" * 8, cpu_mode="protected", icount=10, cs_ip="000B:00010000",
        memory={"mb": 8}, activity=dict(frames_drawn=1, emulated_ns=42),
        stop=dict(seq=30, reason="breakpoint"))
    raw = dict(seq, cs="000B", ds="0013", ss="0013", es="0013", fs="0000", gs="001B",
               cr0="00000011")
    for word, value in zip(("ax", "bx", "cx", "dx", "di", "si", "bp", "sp", "ip", "flags"),
                           (1, 2, 3, 4, 5, 6, 7, 0x20000, 0x10000, 0x40202)):
        raw["e" + word] = f"{value:08X}"
        raw[word] = f"{value & 65535:04X}"
    caches = {k: dict(selector=raw[k], base="00000000", limit=limit,
                      attr="C0FB" if k == "cs" else "C0F3")
              for k, limit in zip(("cs", "ss", "ds", "es"),
                                  ("0001FFFF", "0002FFFF", "0003FFFF", "FFFFFFFF"))}
    raw["system"] = dict(mode="protected", cpl=3, code32=True, segments=caches,
                         cr3="00000000", cr4="00000000")
    probe.registers.return_value = raw

    def request(method, path, *, timeout, if_state_seq):
        assert method == "GET" and if_state_seq == 34
        if path == "/api/xms":
            return dict(seq, a20=True)
        assert path.startswith("/api/memory?addr=lin:0x")
        address = int(path.split("0x")[1].split("&")[0], 16)
        return dict(seq, addr=f"{address:05X}", len=2, base64="EjQ=")

    probe._json_request.side_effect = request
    return session


@pytest.mark.parametrize("space,end", [("code", 0x1ffff), ("stack", 0x2ffff), ("data", 0x3ffff)])
def test_flat_pause(guest, space, end):
    snap = observe(guest, 11, expected_ip=0x10000)
    assert (snap["ip"], snap["esp"], snap["flags"]) == (65536, 131072, 0x40202)
    assert snap["segments"] == dict(cs=11, ss=19, ds=19, es=19, fs=0, gs=27)
    assert snap["general"]["esp"] == snap["esp"]
    assert snap["state_seq"] == 34 and snap["stop_seq"] == 30
    assert read_at(guest, snap, end - 1, 2, space=space) == bytes.fromhex("1234")
    with pytest.raises(RustDOSProbeError):
        read_at(guest, snap, end, 2, space=space)


@pytest.mark.parametrize("path,value", [
    ("paused", False), ("program", ""), ("instance", "x"), ("op", 2), ("input_queue", False),
    ("state_seq", 35), ("quiescent", False), ("cpu_mode", "v86"), ("cs_ip", "000B:0000"),
    ("raw.stop_seq", 29), ("raw.eflags", "00060202"), ("raw.cr0", "80000011"),
    ("raw.system.code32", False), ("raw.sp", "FFFF"), ("raw.system.cpl", True),
    ("raw.system.segments.ss.attr", "80F3"), ("raw.system.segments.ss.attr", "C0F7"),
    ("raw.system.segments.ss.limit", "0001FFFF"), ("raw.system.segments.cs.limit", "0000FFFF"),
    ("raw.system.segments.cs.attr", "C07B"), ("raw.system.segments.es.selector", "0003"),
    ("raw.system.segments.ds.base", "00000001"), ("raw.system.segments.ds.attr", "C0F1"),
])
def test_refuse_inconsistent_cpu(guest, path, value):
    fields = path.split(".")
    item = dict(guest.probe.status.return_value, raw=guest.probe.registers.return_value)
    guest.probe.status.return_value = item
    for name in fields[:-1]:
        item = item[name]
    item[fields[-1]] = value
    with pytest.raises(RustDOSProbeError, match="CPU context"):
        observe(guest, 11)


def test_identity_and_stale_capture(guest):
    with pytest.raises(RustDOSProbeError):
        observe(guest, 8)
    with pytest.raises(RustDOSProbeError):
        observe(guest, 11, expected_ip=0)
    snap = deepcopy(observe(guest, 11))
    guest.run_id = "two"
    with pytest.raises(RustDOSProbeError):
        read_at(guest, snap, 0x10000, 2)
    guest.run_id = "one"
    guest.probe.registers.return_value["eax"] = "00010001"
    with pytest.raises(RustDOSProbeError):
        read_at(guest, snap, 0x10000, 2)


def test_post_read_checks_instance(guest):
    snap = observe(guest, 11)
    state = snap["status"]
    guest.probe.status.side_effect = [state, state, dict(state, instance="fe" * 8)]
    with pytest.raises(RustDOSProbeError):
        read_at(guest, snap, 0x10000, 2)
    assert "/api/memory?" in guest.probe._json_request.call_args.args[1]


@pytest.mark.parametrize("at,size", [(True, 2), (0x10000, True), (0, 2), (0x10000, 65537), (0xffffffff, 2)])
def test_invalid_span(guest, at, size):
    with pytest.raises(RustDOSProbeError):
        read_at(guest, observe(guest, 11), at, size)
