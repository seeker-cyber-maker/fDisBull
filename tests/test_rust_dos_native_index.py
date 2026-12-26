"""Full ECX/ESI/EDI at native string stops and negotiated REP restarts."""
import os
import time
from unittest.mock import Mock

import iced_x86 as ix
import pytest

from fdisbull import rust_dos_native_rep as rep
from fdisbull.project import Project
from fdisbull.rust_dos_access import RustDOSAccessMixin
from fdisbull.rust_dos_boundary import UnqualifiedBoundary, _registers
from fdisbull.rust_dos_strings import string_form, string_plan
from test_rust_dos_native_range import case as case
from test_rust_dos_string_index import CODE, EVENTS, RAM, SETUP


INDEX = "run_data_index32_v1"
GROUP = "run_data_rep_group_v1"
NATIVE = os.environ.get("FDISBULL_NATIVE_RUST_DOS_BIN")
LIVE = pytest.mark.skipif(not NATIVE, reason="requires FDISBULL_NATIVE_RUST_DOS_BIN")


@pytest.fixture
def indexed(case, monkeypatch):
    # STD / REP STOSB, moving down over ABCDE. First store changes E to Z.
    d, raw = case.d, case.raw
    d._native_feature = {INDEX, GROUP, "run_data_range_v1"}.__contains__
    d._rep_group = RustDOSAccessMixin._rep_group.__get__(d)
    d._check_access_endpoint = RustDOSAccessMixin._check_access_endpoint.__get__(d)
    d._checked_cpu_write = Mock(side_effect=AssertionError("forbidden indexed register edit"))
    d.probe.step = Mock(side_effect=AssertionError("no replay"))
    segments = raw["system"]["segments"]
    segments["cs"]["attr"] = "0093"
    segments["es"] = segments["cs"].copy()
    raw.update(eax="0000005A", eflags="00000402", ecx="00000004", edi="00000203", eip="00000100", ip="0100")
    start = dict(raw, state_seq=9, stop_seq=8, ecx="00000005", edi="00000204")
    case.before.update(registers=_registers(start), execution_bytes="67f3aa", ram_bytes="67f3aa",
                       project_address="0x100", address=dict(space="segmented", segment="0x1000", offset="0x100"))
    case.after["cs_ip"] = case.stop["cs_ip"] = case.reply["cs_ip"] = "1000:0100"
    case.stop["registers"] = case.reply["registers"] = raw.copy()
    transfer = dict(access="w", order=0, width=1, linear=0x10204, physical=0x10204, value=0x5a,
                    before="45", after="5A", changed=True)
    case.watch.update(rep_group=1, access="w", linear=0x10204, max_steps=1)
    case.hit.update(bytes="67 F3 AA", first_read=None, reads=0, first_write=transfer, transfer=transfer,
                    rep=dict(before=5, after=4, iterations=1, restarted=True))
    d.probe.registers.side_effect = [start, start, raw]
    d._raw_status.side_effect = [case.initial, case.after, case.after]

    def memory(address, length):
        data = b"ABCDZ" if d.probe.native_control.called else b"ABCDE"
        i = address["offset"] - 0x10200
        return dict(hex=data[i:i + length].hex())

    d.memory.side_effect = memory
    resumed = dict(case.before, registers=_registers(raw), state_seq=12, stop_seq=12, icount=1)
    monkeypatch.setattr(rep, "observe", lambda _: resumed)
    case.start = start
    case.transition = lambda: RustDOSAccessMixin._access_transition(
        d, case.before, time.monotonic() + 5, rep_limit=1, view="rep-element")
    return case


def test_indexed_restart_uses_the_original_cpu_without_edits(indexed):
    final, (op,) = indexed.transition()
    assert final == indexed.after and op["address_bits"] == 32
    restart = op["rep_restart"]
    assert restart["original_ecx"] == 5 and restart["remaining_ecx"] == 4
    assert restart["native_restart"] and restart["register_edits"] == []
    indexed.d.probe.native_control.assert_called_once()
    assert indexed.d.probe.native_control.call_args.args[1]["expected"] == [0x67, 0xf3, 0xaa]
    indexed.d._checked_cpu_write.assert_not_called()


@pytest.mark.parametrize("missing", [INDEX, GROUP])
def test_no_assisted_fallback_without_both_features(indexed, missing):
    d = indexed.d
    d._native_feature = lambda feature: feature != missing
    with pytest.raises(UnqualifiedBoundary, match="instruction view"):
        indexed.transition()
    with pytest.raises(UnqualifiedBoundary, match="negotiated"):
        d._rep_group(indexed.before, [], time.monotonic() + 5, 1)
    d.probe.native_control.assert_not_called()
    d._checked_cpu_write.assert_not_called()


@pytest.mark.parametrize("name,value", [("ecx", 4097), ("ecx", 0x10005), ("edi", 0x10204), ("edi", 3)])
def test_invalid_full_span_refused_before_read_or_dispatch(indexed, name, value):
    indexed.start[name] = f"{value:08X}"
    indexed.before["registers"][name] = value
    with pytest.raises(UnqualifiedBoundary, match="4096|wraps"):
        indexed.transition()
    indexed.d.memory.assert_not_called()
    indexed.d.probe.native_control.assert_not_called()
    indexed.d._checked_cpu_write.assert_not_called()


@pytest.mark.parametrize("name", ["ecx", "edi"])
def test_high_word_drift_closes_owner_without_replay(indexed, name):
    wrong = f'{int(indexed.raw[name], 16) + 0x10000:08X}'
    indexed.raw[name] = indexed.stop["registers"][name] = wrong
    with pytest.raises(UnqualifiedBoundary, match="register"):
        indexed.transition()
    assert indexed.d.closed
    indexed.d.probe.native_control.assert_called_once()
    indexed.d.probe.step.assert_not_called()
    indexed.d._checked_cpu_write.assert_not_called()


@pytest.mark.parametrize("offset,flags,end", [(0xfffe, 2, 0x10000), (1, 0x402, 0xffffffff)])
def test_full_segment_span_allows_only_the_final_index_to_leave(indexed, offset, flags, end):
    code = bytes.fromhex("f367aa")
    ins = ix.Decoder(16, code, ip=0x100).decode()
    regs = dict(indexed.before["registers"], edi=offset, ecx=2, eflags=flags)
    indexed.d.memory.side_effect = lambda address, length: dict(hex="00" * length)
    with pytest.raises(UnqualifiedBoundary, match="wraps"):
        string_plan(indexed.d, ins, code, regs, indexed.start, index32=True)
    operands, after = string_plan(indexed.d, ins, code, regs, indexed.start, index32=True, native_group=True)
    assert after["edi"] == end and operands[0]["length"] == 2


def test_native_indexed_full_4096_dword_group_budget(indexed):
    data = bytes.fromhex("f36766ab")
    ins = ix.Decoder(16, data, ip=0x100).decode()
    regs = dict(indexed.before["registers"], ecx=4096, edi=0xc000, eflags=2)
    indexed.d.memory.side_effect = lambda address, length: dict(hex="00" * length)
    (op,), after = string_plan(indexed.d, ins, data, regs, indexed.start, index32=True,
                               native_group=True, max_string_bytes=4096 * 4)
    assert op["length"] == 16384 and op["repeat_count"] == 4096
    assert after["edi"] == 0x10000 and after["ecx"] == 0


def test_boundary_admission_is_specific_to_indexed_groups(indexed):
    d = indexed.d
    d._access_mapping = lambda *args: (None, 0x10100, None, dict(runtime_bytes=indexed.before["execution_bytes"]))
    boundary = [dict(address="1000:0100", remaining_cx=4095)]
    assert RustDOSAccessMixin._rep_boundaries(d, boundary) == [dict(address="0x10100", remaining_cx=4095)]
    for bad in ("2e67f3aa", "6767f3aa", "67f2aa", "f3aa"):
        indexed.before["execution_bytes"] = bad
        with pytest.raises(ValueError):
            RustDOSAccessMixin._rep_boundaries(d, boundary)
    assert string_form(bytes.fromhex("67f3aa")) is None


def _program(tmp_path, data):
    game = tmp_path / "game"
    game.mkdir()
    path = game / "INDEX.COM"
    path.write_bytes(data)
    return Project.create(tmp_path / "index.fdb", path, image="com")


@LIVE
@pytest.mark.parametrize("real", [False, True])
def test_default_native_indexed_stops_match_checked_endpoints(tmp_path, real):
    # Includes zero ECX with invalid indexes, then eight accesses including
    # non-repeated strings with high ECX and early CMPS/SCAS termination.
    with _program(tmp_path, (CODE + b"\xeb\xfe").ljust(128, b"\0") + RAM) as project:
        project.analyze()
        trials = []
        for native in (False, True):
            binary = NATIVE if native else os.environ.get("RUST_DOS_BIN") or NATIVE
            with project.debugger(binary, tmp_path / "game", backend="rust-dos", deterministic=True,
                                  real_mode=real, native_extensions=native) as d:
                assert d.status()["cpu_mode"] == ("real" if real else "v86")
                if native:
                    assert d._native_feature(INDEX)
                point = d.breakpoint("1000:0180", length=len(RAM), access="rw",
                                     **({} if native else {"view": "instruction"}))
                ip = 0x100 + len(SETUP)
                rows = []
                for code, name, eax, ecx, esi, edi, spans in EVENTS:
                    ip += len(bytes.fromhex(code))
                    stop = d.run(timeout_ms=10000)
                    assert stop["outcome"] == "breakpoint" and stop["breakpoint_id"] == point["breakpoint_id"]
                    regs = d.registers()
                    assert int(regs["ip"], 16) == ip
                    values = tuple(int(regs[k], 16) for k in ("eax", "ecx", "esi", "edi"))
                    assert values == (eax, ecx, esi, edi)
                    rows.append((ip, values, int(regs["flags"], 16) & 0xcd5,
                                 d.memory("1000:0180", length=len(RAM))["hex"]))
                    if native:
                        watch = stop["native_data_watch"]
                        hit = watch["hit"]
                        assert watch["verified"] and bytes.fromhex(hit["bytes"]) == bytes.fromhex(code.split()[-1])
                        width = {"B": 1, "W": 2, "D": 4}[name[-1]]
                        offset, size = spans[0]
                        first = offset + (size - width if int(regs["flags"], 16) & 0x400 else 0)
                        assert hit["transfer"]["linear"] == d.runtime_base + 0x80 + first
                        assert hit["transfer"]["width"] == width
                        if any(prefix in bytes.fromhex(code.split()[-1]) for prefix in (0xf2, 0xf3)):
                            assert hit["rep"] == dict(before=ecx + size // width, after=ecx,
                                                      iterations=size // width, restarted=False)
                trials.append(rows)
        assert trials[0] == trials[1]


@LIVE
@pytest.mark.parametrize("real", [False, True])
@pytest.mark.parametrize("view", ["rep-element", "rep-boundary"])
def test_live_indexed_movsd_restores_nothing_by_edit(tmp_path, real, view):
    data = (CODE + b"\xeb\xfe").ljust(128, b"\0") + RAM
    with _program(tmp_path, data) as project:
        project.analyze()
        with project.debugger(NATIVE, tmp_path / "game", backend="rust-dos", deterministic=True,
                              real_mode=real, native_extensions=True) as d:
            assert d._native_feature(INDEX) and d._native_feature(GROUP)
            site = 0x100 + len(SETUP)
            cuts = [dict(address=f"1000:{site:04x}", remaining_cx=1)] if view == "rep-boundary" else None
            d.breakpoint("1000:0180", access="rw", length=len(RAM), view=view, rep_boundaries=cuts)
            d.probe.write_registers = Mock(side_effect=AssertionError("no register edits"))
            hit = d.run(timeout_ms=10000)
            restart, = hit["rep_restarts"]
            assert restart["native_restart"] and restart["register_edits"] == []
            assert (restart["original_ecx"], restart["remaining_ecx"], restart["restart_ip"]) == (2, 1, site)
            for left, ip in [(1, site), (0, site + 4)]:
                if not left:
                    assert d.run(timeout_ms=10000)["rep_restarts"] == []
                regs = d.registers()
                assert tuple(int(regs[k], 16) for k in ("ecx", "esi", "edi", "ip")) == (
                    left, 0x188 - left * 4, 0x198 - left * 4, ip)
            d.probe.write_registers.assert_not_called()


@LIVE
@pytest.mark.parametrize("setup", ["66be80010100 66b902000000", "66be80010000 66b902000100"])
def test_live_invalid_index_or_count_interrupts_before_alias(tmp_path, setup):
    code = bytes.fromhex("66bf90010000 " + setup + " 67f3a4 ebfe")
    with _program(tmp_path, code.ljust(128, b"\0") + RAM) as project:
        with project.debugger(NATIVE, tmp_path / "game", backend="rust-dos", deterministic=True,
                              native_extensions=True) as d:
            assert d._native_feature(INDEX)
            d.breakpoint("1000:0180", access="rw", length=len(RAM))
            hit = d.run(timeout_ms=5000)
            assert hit["outcome"] == "data_interrupted" and hit["steps"] == 3
            assert int(d.registers()["ip"], 16) == 0x112
            assert d.memory("1000:0180", length=len(RAM))["hex"] == RAM.hex()
