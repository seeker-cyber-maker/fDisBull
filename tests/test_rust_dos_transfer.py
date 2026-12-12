"""Stopped-state transfer evidence from stock Rust-DOS and malformed replies."""

import base64
import hashlib
import os

import pytest

from fdisbull.rust_dos_probe import RustDOSProbe, RustDOSProbeError
from fdisbull.rust_dos_transfer import batching, snapshot


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
@pytest.mark.parametrize("real_mode", [False, True])
def test_stock_profile_snapshot_and_batching(tmp_path, real_mode):
    guest = tmp_path / "guest"
    guest.mkdir()
    (guest / "LOOP.COM").write_bytes(bytes.fromhex("40 43 ff060002 ebf8").ljust(258, b"\0"))
    with RustDOSProbe(os.environ["RUST_DOS_BIN"], guest, deterministic=True,
                      real_mode=real_mode, launch_fast_ms=2000) as probe:
        probe.start_program("LOOP.COM")
        before = snapshot(probe)
        cursor = probe.frames(after=0)["count"]
        target = before["guest_ns"] // 1_000_000 + 1000
        op = probe._json_request("POST", "/api/control/resume", {"until_ms": target}, timeout=2)["op"]
        stop = probe._json_request("GET", f"/api/control/wait?op={op}&timeout_ms=5000", timeout=6)
        assert stop["op"] == op and stop["reason"] == "time"
        after = snapshot(probe)
        page = probe.frames(after=cursor)
        evidence = batching(page, cursor, before["guest_ns"], after["guest_ns"])
        assert evidence["observed"] and evidence["consecutive"] >= 2
        assert after["cpu_mode"] == ("real" if real_mode else "v86")
        assert before["cycles_per_ms"] == after["cycles_per_ms"] == 10000
        assert before["ram_sha256"] != after["ram_sha256"]
        assert before["icount"] < after["icount"]
    assert probe.returncode == 0


class StoppedProbe:
    address = "lin:0x00000"

    def __init__(self):
        seq = dict(state_seq=7, stop_seq=5)
        self.initial = dict(**seq, paused=True, program="LOOP.COM", cpu_mode="real",
                            cs_ip="1234:0100", cycles_per_ms=10000, icount=1,
                            activity=dict(emulated_ns=1234567), deterministic=dict(emulated_ms=1))
        self.final = dict(self.initial)
        self.statuses = iter((self.initial, self.final))
        names = ("cs", "ds", "es", "ss", "fs", "gs")
        segments = {name: dict(selector="1234", base="00012340", attr="0093", limit="0000FFFF")
                    for name in names}
        self.raw = dict(**seq, ip="0100", eip="00000100", cr0="00000010", eflags="00000202",
                        system=dict(mode="real", code32=False, segments=segments))
        self.raw.update(dict.fromkeys(names, "1234"))
        self.raw.update(dict.fromkeys(("eax", "ebx", "ecx", "edx", "esi", "edi", "ebp", "esp"), "00000000"))
        self.ram = bytes(range(256)) * 2560
        self.page = dict(**seq, addr="00000", len=len(self.ram), base64=base64.b64encode(self.ram).decode())

    def status(self):
        return next(self.statuses)

    def registers(self):
        return self.raw

    def _json_request(self, method, path, *, timeout, if_state_seq):
        assert method == "GET" and path == f"/api/memory?addr={self.address}&len=655360&format=base64"
        assert if_state_seq == 7 and timeout > 0
        return self.page


def test_snapshot_is_portable_and_digest_only():
    probe = StoppedProbe()
    state = snapshot(probe)
    assert set(state) == {"program", "cpu_mode", "cs_ip", "cycles_per_ms", "icount", "guest_ns",
                          "registers", "segments", "cr0", "ram_sha256"}
    assert state["ram_sha256"] == hashlib.sha256(probe.ram).hexdigest()
    assert state["segments"]["cs"]["base"] == 0x12340
    assert state["registers"]["eip"] == 0x100 and state["cr0"] == 16


@pytest.mark.parametrize("source,field,value", [
    ("initial", "paused", 1), ("initial", "stop_seq", False), ("initial", "deterministic", None),
    ("initial", "program", ""), ("initial", "cycles_per_ms", 0), ("initial", "icount", True),
    ("initial", "activity", {"emulated_ns": 999}), ("initial", "cs_ip", "1234:0101"),
    ("raw", "state_seq", 8), ("raw", "stop_seq", 6), ("raw", "cr0", "80000000"),
    ("raw", "eflags", "00020202"), ("raw", "eax", None), ("raw", "system", {}),
    ("page", "state_seq", 8), ("page", "stop_seq", 4), ("page", "addr", "00010"),
    ("page", "len", 655359), ("page", "base64", "AAAA"), ("page", "base64", "AA!!"),
    ("final", "state_seq", 8), ("final", "stop_seq", 6), ("final", "paused", False),
    ("final", "icount", 2), ("final", "cs_ip", "1234:0101"), ("final", "program", "OTHER.COM"),
])
def test_snapshot_refuses_partial_inconsistent_or_malformed_evidence(source, field, value):
    probe = StoppedProbe()
    getattr(probe, source)[field] = value
    with pytest.raises(RustDOSProbeError):
        snapshot(probe)


@pytest.mark.parametrize("field,value", [
    ("selector", "1235"), ("base", "xyz"), ("limit", None), ("attr", "093"),
])
def test_snapshot_checks_every_segment_cache(field, value):
    probe = StoppedProbe()
    probe.raw["system"]["segments"]["gs"][field] = value
    with pytest.raises(RustDOSProbeError):
        snapshot(probe)


def test_batched_guest_advances_ignore_host_timings_and_round_guest_stop():
    page = dict(first=5, count=9, end_ms=[10, 140.0, 270, 300], ms=["redacted"])
    assert batching(page, 5, 505650, 300000050) == dict(observed=True, complete=True,
                                                       records=4, consecutive=2)


@pytest.mark.parametrize("page", [
    None, {}, dict(first=6, count=9, end_ms=[10, 140, 270]),
    dict(first=5, count=9, end_ms=[10, 140, 270]),
    dict(first=5, count=8.0, end_ms=[10, 140, 270]),
    dict(first=5, count=8, end_ms=[10, 140, 269]),
    dict(first=5, count=9, end_ms=[0, 10, 140, 270]),
    dict(first=5, count=9, end_ms=[10, 140, 270, 271]),
    dict(first=5, count=9, end_ms=[10, 140, 270, 270]),
    dict(first=5, count=10, end_ms=[10, 140, 270, 260, 270]),
    dict(first=5, count=9, end_ms=[True, 10, 140, 270]),
    dict(first=5, count=8, end_ms=[10, float("nan"), 270]),
    dict(first=5, count=8, end_ms=[10, float("inf"), 270]),
    dict(first=5, count=8, end_ms=[10, "140", 270]),
    dict(first=5, count=8, end_ms=[10, 140.001, 270]),
])
def test_no_evidence_from_incomplete_or_invalid_frame_page(page):
    assert batching(page, 5, 505650, 270000000) == dict(observed=False, complete=False,
                                                       records=0, consecutive=0)


@pytest.mark.parametrize("ends", [[130], [10, 140], [10, 140, 150, 280], [10, 30, 50, 70]])
def test_one_or_isolated_advances_are_insufficient(ends):
    page = dict(first=0, count=len(ends), end_ms=ends)
    result = batching(page, 0, 0, ends[-1] * 1000000)
    assert result["complete"] and not result["observed"]


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
@pytest.mark.parametrize("real_mode", [False, True])
def test_exit_state_round_trip_requires_explicit_permission(tmp_path, real_mode):
    guest = tmp_path / "guest"
    guest.mkdir()
    (guest / "DONE.COM").write_bytes(bytes.fromhex("b8 25 4c cd 21"))
    binary = os.environ["RUST_DOS_BIN"]
    start, end = tmp_path / "start.sav", tmp_path / "end.sav"
    with RustDOSProbe(binary, guest, deterministic=True, real_mode=real_mode) as parent:
        parent.start_program("DONE.COM")
        initial = snapshot(parent)
        parent.save_state(start)
        with RustDOSProbe(binary, guest, deterministic=True, real_mode=real_mode, launch_fast_ms=1000) as worker:
            worker.start_program("DONE.COM")
            worker.load_state(start)
            worker.arm_exit_stop()
            assert snapshot(worker) == initial
            op = worker._json_request("POST", "/api/control/resume", {"until_ms": 1000}, timeout=2)["op"]
            stop = worker._json_request("GET", f"/api/control/wait?op={op}&timeout_ms=5000", timeout=6)
            assert stop["op"] == op and stop["reason"] == "program_exit"
            assert stop["exit"]["name"] == "DONE.COM" and stop["exit"]["code"] == 37
            with pytest.raises(RustDOSProbeError):
                snapshot(worker)
            finished = snapshot(worker, allow_ended=True)
            assert finished["program"] == ""
            worker.save_state(end)
        assert snapshot(parent) == initial
        parent.load_state(end)
        parent.arm_exit_stop()
        assert snapshot(parent, allow_ended=True) == finished


@pytest.mark.parametrize("ends", [[200, 330, 460], [10, 140, 270, 500]])
def test_long_guest_gaps_censor_the_whole_window(ends):
    page = dict(first=0, count=len(ends), end_ms=ends)
    assert not batching(page, 0, 0, ends[-1] * 1000000)["observed"]


# Authored DOS COM. The descriptor table and loop live entirely in the
# program image. The debugger ends this isolated run at a guest-time bound.
PROTECTED_LOOP = bytes.fromhex(
    "fa 6631c0 8cc8 66c1e004 "    # EAX = CS * 16
    "660540010000 66a35001 "       # flat code pointer to the loop
    "6683c020 66a35a01 "           # GDT at 0160
    "660f01165801 "                # LGDT [0158]
    "0f20c0 0c01 0f22c0 "          # set PE
    "66ff2e5001"                   # far jump through [0150]
).ljust(0x40, b"\0") + bytes.fromhex("40 ebfd").ljust(0x10, b"\0") + bytes.fromhex(
    "00000000 0800 0000 "           # offset, code selector, padding
    "0f00 00000000 0000 "           # table limit, base, padding
    "0000000000000000 ffff0000009acf00"  # null and flat 32-bit code
)


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
def test_stock_protected_transfer_is_not_a_dos_mapping(tmp_path):
    guest = tmp_path / "guest"
    guest.mkdir()
    (guest / "PM.COM").write_bytes(PROTECTED_LOOP)
    checkpoint = tmp_path / "protected.sav"
    with RustDOSProbe(os.environ["RUST_DOS_BIN"], guest, deterministic=True,
                      real_mode=True, launch_fast_ms=1000) as probe:
        probe.start_program("PM.COM")
        initial = snapshot(probe)
        assert initial["cpu_mode"] == "real"
        op = probe._json_request("POST", "/api/control/resume", {"until_ms": 500}, timeout=2)["op"]
        stop = probe._json_request("GET", f"/api/control/wait?op={op}&timeout_ms=5000", timeout=6)
        assert stop["op"] == op and stop["reason"] == "time"
        live = probe.status()
        assert live["cpu_mode"] == "protected"
        with pytest.raises(RustDOSProbeError):
            snapshot(probe)
        endpoint = snapshot(probe, allow_mode_change=True, expected_stop=live)
        assert endpoint["registers"]["cs"] == 8
        assert endpoint["registers"]["eip"] in (initial["registers"]["cs"] * 16 + 0x140,
                                                initial["registers"]["cs"] * 16 + 0x141)
        assert endpoint["system"]["code32"] and endpoint["segments"]["cs"]["base"] == 0
        assert "project_address" not in endpoint
        probe.save_state(checkpoint)
    with RustDOSProbe(os.environ["RUST_DOS_BIN"], guest, deterministic=True, real_mode=True) as owner:
        owner.start_program("PM.COM")
        owner.load_state(checkpoint)
        assert snapshot(owner, allow_mode_change=True, expected_stop=owner.status()) == endpoint


@pytest.mark.parametrize("expected", [
    {}, {"state_seq": 7}, {"stop_seq": 5}, {"state_seq": 7, "stop_seq": 6},
    {"state_seq": 6, "stop_seq": 5}, {"state_seq": 7.0, "stop_seq": 5},
    {"state_seq": 7, "stop_seq": True},
])
def test_snapshot_rejects_incomplete_or_stale_expected_stop(expected):
    with pytest.raises(RustDOSProbeError):
        snapshot(StoppedProbe(), expected_stop=expected)


def _paged_probe(mode):
    probe = StoppedProbe()
    probe.address = "0x00000"
    system = probe.raw["system"]
    protected = mode == "protected"
    probe.raw.update(cr0="80000011", eflags="00020202" if mode == "v86" else "00000202")
    system.update(mode=mode, cpl=3 if mode == "v86" else 0, code32=protected,
                  cr2="00000000", cr3="00004000", cr4="00000000",
                  gdtr=dict(base="00003000", limit="00FF"), idtr=dict(base="00005000", limit="07FF"),
                  tr=dict(selector="0028", attr="008B", base="00001000", limit="00000067"),
                  ldtr=dict(selector="0000", attr="0000", base="00000000", limit="00000000"))
    if protected:
        probe.raw.update(cs="0008", eip="12340100")
        system["segments"]["cs"].update(selector="0008", base="00000000", attr="C09B", limit="FFFFFFFF")
    for status in (probe.initial, probe.final):
        status.update(cpu_mode=mode, cs_ip="0008:12340100" if protected else "1234:0100")
    return probe


@pytest.mark.parametrize("mode", ["protected", "v86"])
def test_paged_mode_requires_explicit_permission_and_physical_ram(mode):
    with pytest.raises(RustDOSProbeError):
        snapshot(_paged_probe(mode))
    probe = _paged_probe(mode)
    state = snapshot(probe, allow_mode_change=True, expected_stop=probe.initial)
    assert state["system"]["cr3"] == 0x4000
    assert state["system"]["tr"]["limit"] == 0x67
    assert state["registers"]["eip"] == (0x12340100 if mode == "protected" else 0x100)
    assert state["ram_sha256"] == hashlib.sha256(probe.ram).hexdigest()


@pytest.mark.parametrize("mode,field,value", [
    ("real", "cr0", "80000010"), ("protected", "cr0", "80000010"),
    ("protected", "eflags", "00020202"), ("v86", "eflags", "00000202"),
    ("protected", "ip", "0101"), ("protected", "eip", "00000100"),
])
def test_mode_change_still_checks_cr0_vm_and_full_ip(mode, field, value):
    probe = _paged_probe(mode)
    probe.raw[field] = value
    with pytest.raises(RustDOSProbeError):
        snapshot(probe, allow_mode_change=True)


@pytest.mark.parametrize("field,value", [
    ("code32", False), ("code32", 1), ("cpl", True), ("cpl", 4), ("cr3", "BAD"),
    ("tr", {}), ("ldtr", None), ("gdtr", {"base": "00000000"}), ("idtr", {"limit": "07FF"}),
])
def test_mode_change_refuses_invalid_extended_system(field, value):
    probe = _paged_probe("protected")
    probe.raw["system"][field] = value
    with pytest.raises(RustDOSProbeError):
        snapshot(probe, allow_mode_change=True)


def test_contiguous_frame_history_counts_across_page_boundaries():
    from fdisbull.rust_dos_transfer import FrameHistory

    history = FrameHistory(41, 0)
    history.append(dict(first=41, count=43, end_ms=[10, 140]))
    history.append(dict(first=43, count=43, end_ms=[]))
    history.append(dict(first=43, count=44, end_ms=[270]))
    history.append(dict(first=44, count=45, end_ms=[300]))
    assert (history.cursor, history.pages) == (45, 3)
    assert history.finish(300000050) == dict(observed=True, complete=True, records=4, consecutive=2)


@pytest.mark.parametrize("bad", [
    dict(first=2, count=4, end_ms=[270, 400]),
    dict(first=4, count=5, end_ms=[400]),
    dict(first=3, count=4, end_ms=[250]),
    dict(first=3, count=4, end_ms=[450]),
    dict(first=3, count=1028, end_ms=[270 + 10 * i for i in range(1, 1026)]),
])
def test_dropped_reordered_or_oversize_history_never_preserves_earlier_success(bad):
    from fdisbull.rust_dos_transfer import FrameHistory

    history = FrameHistory(0, 0)
    history.append(dict(first=0, count=3, end_ms=[10, 140, 270]))
    assert history.finish(270000000)["observed"]
    history.append(bad)
    assert not history.valid
    assert not history.finish(270000000)["observed"]
    assert not history.finish(400000000)["complete"]
