"""Checked source segments for native and substituted DOS string operations."""

import json
import os

import iced_x86 as ix
import pytest

from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from fdisbull.rust_dos_probe import RustDOSProbeError
from fdisbull.rust_dos_strings import string_form, string_plan
from test_rust_dos_layers import machine, start


native = pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
paired = pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                            reason="requires paired DOS debuggers")


def _program(layered):
    # DS is deliberately one paragraph above CS, ES and SS. SI and DI
    # have nonzero upper halves. The final comparison stops on byte 3 of 4.
    program = bytearray.fromhex("8cc8 40 8ed8 b83412 66be8001bbaa 66bfa001ddcc 66b902007856 fc")
    patches = []
    stops = []
    for setup, code in (("", "2666a5"), ("", "26f3ad"), ("be8001 b90200", "2ef3a4"),
                        ("", "36ac"), ("fd be8301 bfb301 b90400", "f326a6"), ("9c 5d fc", "3eac")):
        program.extend(bytes.fromhex(setup))
        data = bytes.fromhex(code)
        ram = b"\x90" * len(data) if layered else data
        patches.append(dict(address=f"1000:{0x100+len(program):04x}", expected_hex=ram.hex(), data_hex=code))
        program.extend(ram)
        stops.append(0x100 + len(program))
    program.extend(bytes.fromhex("ebfe"))
    return (program.ljust(128, b"\0") + bytes.fromhex("1122334455667788").ljust(16, b"\0")
            + b"\xaa".ljust(32, b"\0") + bytes.fromhex("11993344")), patches, stops


@paired
@pytest.mark.parametrize("real_mode", [False, True])
@pytest.mark.parametrize("layered", [False, True])
def test_paired_checked_string_sources(tmp_path, layered, real_mode):
    code, patches, stops = _program(layered)
    with machine(tmp_path, code.hex()) as p:
        if layered:
            layer = p.debug_layer("sources", kind="execute", patches=patches)["layer"]
        results = []
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            exe = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with p.debugger(exe, tmp_path / "game", backend=backend, deterministic=rust,
                            real_mode=rust and real_mode) as d:
                if layered:
                    d.layers([layer])
                view = ("layered" if layered else "instruction") if rust else ("execute" if layered else "static")
                d.breakpoint("1000:0180", length=52, access="rw", view=view)
                trial = []
                for i, ip in enumerate(stops):
                    # DOSBox-X may pause at the prefix between repeat
                    # elements. Check every restart and compare whole
                    # instructions at the matching post-instruction stops.
                    count = {1: 2, 2: 2, 4: 4}.get(i, 1)
                    remaining = count
                    for _ in range(count):
                        hit = d.run(timeout_ms=10000)
                        assert hit["outcome"] == "breakpoint", (backend, i, hit)
                        regs = d.registers()
                        if int(regs["ip"], 16) == ip:
                            break
                        assert not rust and int(regs["ip"], 16) == ip - 3 and count > 1
                        current = int(regs["general"]["ecx"], 16) & 0xffff
                        assert 0 < current < remaining
                        remaining = current
                        used = count - current
                        si = {1: 0x184 + 2*used, 2: 0x180 + used, 4: 0x183 - used}[i]
                        di = {1: 0x1a4, 2: 0x1a4 + used, 4: 0x1b3 - used}[i]
                        assert int(regs["general"]["esi"], 16) == 0xaabb0000 | si
                        assert int(regs["general"]["edi"], 16) == 0xccdd0000 | di
                    else:
                        pytest.fail("String did not reach its whole-instruction stop")
                    general = regs["general"]
                    trial.append((*(int(general[k], 16) for k in ("esi", "edi", "ecx")),
                                  int(general["eax"], 16) & 0xffff, d.memory("1000:01a0", length=6)["hex"]))
                    if rust:
                        ops = hit["stop_reason"]["data_accesses"]
                        assert ops[0]["segment"] == ("es", "es", "cs", "ss", "es", "ds")[i]
                        assert ops[0]["native_fetch"] is hit["stop"]["native_fetch"] is (not layered)
                        if i == 4:
                            assert [op["offset"] for op in ops] == [0x181, 0x1b1]
                            assert [op["before_hex"] for op in ops] == ["223344", "993344"]
                            assert all(op["repeat_count"] == 3 and op["requested_count"] == 4 for op in ops)
                        if layered:
                            sub, = hit["substitutions"]
                            assert sub["native_cycles"] == sub["guest_elapsed_ns"] == sub["patch_bytes_written"] == 0
                            assert not sub["native_fetch"] and not sub["timing_reproduced"]
                assert int(general["ebp"], 16) & 0xc41 == 0xc01
                assert d.memory("1000:0100", length=64)["hex"] == code[:64].hex()
                results.append(trial)
        assert results[0] == results[1]
        assert results[0][-1] == (0xaabb0181, 0xccdd01b0, 0x56780001, 0x88aa, "112233441122")


@native
def test_layer_trace_copies_original_code_without_fetch_or_guest_time(tmp_path):
    code = bytes.fromhex("be0a01 bf8001 b90400 fc 11223344 a18001 ebfe").ljust(132, b"\0")
    with machine(tmp_path, code.hex()) as p, start(p, tmp_path) as d:
        d.layer_patch("copy", "1000:010a", kind="execute", expected_hex="11223344", data_hex="2ef3a490")
        result = d.trace(count=7, view="layered", timeout_ms=12000)
        path = tmp_path / "trace.json"
        p.debug_export(result["artifact"], path)
        doc = json.loads(path.read_bytes())
        assert [group["count"] for group in doc["native_traces"]] == [4, 1]
        assert doc["complete"] and doc["native_steps"] == 5 and doc["substitutions"] == 2
        copy, nop, load = doc["events"][4:]
        assert copy["icount"] == nop["icount"] == load["icount"]
        assert not copy["native_fetch"] and not nop["native_fetch"] and load["native_fetch"]
        sub = copy["substitution"]
        assert sub["guest_elapsed_ns"] == sub["native_cycles"] == sub["patch_bytes_written"] == 0
        assert sub["guest_ram_bytes_written"] == 4
        src, dst = sub["data_accesses"]
        assert src["segment"] == "cs" and src["access"] == "r"
        assert dst["segment"] == "es" and dst["access"] == "w"
        assert src["before_hex"] == dst["after_hex"] == d.memory("1000:010a", length=4)["hex"] == "11223344"
        assert d.registers()["ax"] == "2211"


@pytest.mark.parametrize("code", ["2eaa", "36af", "2e2ef3a4", "f32ef3a7", "6464ac", "6526a4", "672eac"])
def test_ignore_no_extra_string_prefixes(code):
    assert string_form(bytes.fromhex(code)) is None


@pytest.mark.parametrize("code,si,di,cx,attr,reason", [
    ("2666a5", 0x180, 0x182, 1, "0093", "Overlapping"),
    ("2666a5", 0xfffd, 0x182, 1, "0093", "wraps"),
    ("2666a5", 0x180, 0x190, 1, "4093", "cache"),
    ("26f3ad", 0x180, 0x190, 3, "4093", "cache"),
    ("26f3ad", 0xfffe, 0x190, 1, "0093", "wraps"),
    ("26f3ad", 0x180, 0x190, 129, "0093", "256 bytes"),
    ("26f3a6", 0x180, 0x19e, 4, "0093", "mapped DOS image"),
])
def test_string_extent_and_cache_checked_before_read(code, si, di, cx, attr, reason):
    class NoReads:
        runtime_base, module_size = 0x10100, 0xa0

        def memory(self, *args, **kwargs):
            pytest.fail("Invalid string extent reached memory")

    data = bytes.fromhex(code)
    ins = ix.Decoder(16, data, ip=0x100).decode()
    cache = dict(selector="1000", base="00010000", limit="0000ffff", attr=attr)
    raw = dict(cr0="00000000", system=dict(mode="real", code32=False, segments={"es": cache}))
    regs = dict(eip=0x100, cs=0x1000, es=0x1000, eflags=2, esi=si, edi=di, ecx=cx)
    with pytest.raises(UnqualifiedBoundary, match=reason):
        string_plan(NoReads(), ins, data, regs, raw, substitution=True)


@native
def test_substitution_closes_if_guest_clock_advances(tmp_path, monkeypatch):
    with machine(tmp_path, "909090 ebfe") as p, start(p, tmp_path) as d:
        d.layer_patch("direction", "1000:0100", kind="execute", expected_hex="90", data_hex="fd")
        status = d._raw_status
        before = status()

        def drift():
            reply = status()
            if reply["state_seq"] != before["state_seq"]:
                reply["activity"]["emulated_ns"] += 1
            return reply

        monkeypatch.setattr(d, "_raw_status", drift)
        with pytest.raises(RustDOSProbeError, match="unrelated CPU state"):
            d.step()
        assert d.closed and not p._live_debuggers
