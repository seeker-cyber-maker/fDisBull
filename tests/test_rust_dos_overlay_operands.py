"""Differential DOS execution with checked operands and untouched code RAM."""
import os
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from fdisbull.rust_dos_probe import RustDOSProbeError
from test_rust_dos_layers import machine, start


native = pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
paired = pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                            reason="requires paired DOS debuggers")


@pytest.mark.parametrize("code,attr", [
    ("a0f000", "0097"), ("a1f000", "0097"), ("a1f000", "0099"),
    ("a34001", "0091"), ("a24001", "009B"), ("a1f000", "0083"),
])
def test_retained_segment_denies_access_before_an_overlay_reads_ram(code, attr):
    from fdisbull.rust_dos_overlay import _plan_substitution

    regs = dict(cs=0x1000, ds=0x1001, eip=0x100, eax=0xab00, eflags=0x202)
    ds = dict(base="00010010", selector="1001", limit="0000FFFF", attr=attr)
    raw = dict(system=dict(mode="real", segments=dict(ds=ds)))
    session = SimpleNamespace(memory=Mock(side_effect=AssertionError("unverified RAM access")))
    with pytest.raises(UnqualifiedBoundary, match="segment cache"):
        _plan_substitution(bytes.fromhex(code), regs, session=session, raw=raw)
    session.memory.assert_not_called()


@pytest.mark.parametrize("attr", ["0091", "0093", "009B"])
def test_readable_ds_alias_loads_the_original_instruction(attr):
    from fdisbull.rust_dos_overlay import _plan_substitution

    regs = dict(cs=0x1000, ds=0x1001, eip=0x100, eax=0xab00, eflags=0x202)
    ds = dict(base="00010010", selector="1001", limit="0000FFFF", attr=attr)
    raw = dict(system=dict(mode="real", segments=dict(ds=ds)))
    session = SimpleNamespace(memory=Mock(return_value={"hex":"b834"}))
    changes, undefined, ops = _plan_substitution(bytes.fromhex("a1f000"), regs, session=session, raw=raw)
    session.memory.assert_called_once_with({"space":"linear", "offset":0x10100}, length=2)
    assert changes == {"eip":0x103, "eax":0x34b8} and not undefined
    assert ops[0]["linear"] == 0x10100 and ops[0]["before_hex"] == "b834"


@paired
@pytest.mark.parametrize("real_mode", [False, True])
def test_layered_address32_reads_underlay_and_redirects_through_sib(tmp_path, real_mode, monkeypatch):
    intro = bytes.fromhex("66bb12010000 66bd80010000 66b902000000")
    # Read the RAM beneath the first substitution through CS:EBX. Store
    # through SS:[EBP+ECX*2-4], increment byte 1 through ES, then read
    # back the dword twice (substitution followed by a native fetch).
    patch = bytes.fromhex("2e67668b03 676689444dfc 2667fe4501 67668b5d00")
    ram = bytes.fromhex("b8112233").ljust(len(patch), b"\x90")
    code = (intro + ram + bytes.fromhex("668b168001 ebfe")).ljust(132, b"\0")
    with machine(tmp_path, code.hex()) as p:
        layer = p.debug_layer("indexed", kind="execute", patches=[dict(
            address="1000:0112", expected_hex=ram.hex(), data_hex=patch.hex())])["layer"]
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            exe = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with p.debugger(exe, tmp_path / "game", backend=backend, deterministic=rust,
                            real_mode=rust and real_mode) as d:
                if rust:
                    writes = []
                    write = d.probe.write_memory

                    def record(address, data_hex, **kw):
                        writes.append((address, data_hex))
                        return write(address, data_hex, **kw)

                    monkeypatch.setattr(d.probe, "write_memory", record)
                d.layers([layer])
                d.breakpoint("1000:0181", access="rw", view="layered" if rust else "execute")
                for ip, data, segment, access, steps in (
                        (0x11d, "b8112233", "ss", "w", 3),
                        (0x122, "b8122233", "es", "rw", 0),
                        (0x127, "b8122233", "ss", "r", 0),
                        (0x12c, "b8122233", "ds", "r", 1)):
                    hit = d.run(timeout_ms=8000)
                    assert hit["outcome"] == "breakpoint", hit
                    assert int(d.registers()["ip"], 16) == ip
                    assert d.memory("1000:0180", length=4)["hex"] == data
                    assert d.memory("1000:0112", length=len(ram))["hex"] == ram.hex()
                    if rust:
                        assert hit["native_steps"] == steps and not hit["native_fetch_overlay"]
                        op = hit["stop_reason"]["data_access"]
                        assert (op["segment"], op["access"]) == (segment, access)
                        assert op["native_fetch"] is hit["stop"]["native_fetch"] is (ip == 0x12c)
                        if ip != 0x12c:
                            assert op["address_bits"] == 32 and not op["hardware_bus_observed"]
                        if ip == 0x11d:
                            read, store = hit["substitutions"]
                            assert read["data_accesses"][0]["before_hex"] == ram[:4].hex()
                            assert read["data_accesses"][0]["segment"] == "cs"
                            assert store["guest_ram_bytes_written"] == 4
                        assert all(s["patch_bytes_written"] == 0 for s in hit["substitutions"])
                regs = d.registers()["general"]
                assert [int(regs[k], 16) for k in ("eax", "ebx", "edx")] == [
                    0x332211b8, 0x332212b8, 0x332212b8]
                if rust:
                    # Check the actual requests, including any transient writes.
                    assert writes == [(d._address_string(dict(space="linear", offset=d.runtime_base + delta),
                                                         length=len(value) // 2)[0], value)
                                      for delta, value in ((0x80, "b8112233"), (0x81, "12"))]


@paired
@pytest.mark.parametrize("real_mode", [False, True])
def test_layered_push_and_move_segment_sources(tmp_path, real_mode):
    # Load ES natively. PUSH ES and MOV [0180],ES must use the updated
    # selector, while MOV CX,CS and PUSH CS use the actual load segment.
    intro = bytes.fromhex("bc8001 b83412 8ec0 66b9addeefbe")
    patch = bytes.fromhex("06 58 8cc9 8c068001 0e 5a")
    ram = b"\x90" * len(patch)
    code = (intro + ram + bytes.fromhex("8b1e8001 ebfe")).ljust(132, b"\0")
    with machine(tmp_path, code.hex()) as p:
        layer = p.debug_layer("selectors", kind="execute", patches=[dict(
            address="1000:010e", expected_hex=ram.hex(), data_hex=patch.hex())])["layer"]
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            exe = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with p.debugger(exe, tmp_path / "game", backend=backend, deterministic=rust,
                            real_mode=rust and real_mode) as d:
                d.layers([layer])
                cs = int(d.registers()["cs"], 16)
                d.breakpoint("1000:011c", view="execute")
                hit = d.run(timeout_ms=8000)
                assert hit["outcome"] == "breakpoint", hit
                regs = d.registers()
                assert int(regs["segments"]["es"], 16) == 0x1234
                general = regs["general"]
                assert int(general["ecx"], 16) == 0xbeef0000 | cs
                assert [int(general[k], 16) & 0xffff for k in ("eax", "ebx", "edx", "esp")] == [
                    0x1234, 0x1234, cs, 0x180]
                assert d.memory("1000:017e", length=4)["hex"] == cs.to_bytes(2, "little").hex() + "3412"
                assert d.memory("1000:010e", length=len(ram))["hex"] == ram.hex()
                if rust:
                    assert hit["native_steps"] == 5
                    edits = hit["substitutions"]
                    assert [s["guest_ram_bytes_written"] for s in edits] == [2, 0, 0, 2, 2, 0]
                    assert all(not s["native_fetch"] and not s["patch_bytes_written"] for s in edits)
                    assert edits[2]["data_accesses"] == []


@native
def test_ambiguous_or_unsafe_substitution_is_refused_before_any_edit(tmp_path, monkeypatch):
    # AX=CS=DS, so a MOV DS,AX would reload the same selector. SP-2
    # aliases the first byte of the effective instruction.
    code = bytes.fromhex("8cc8 bc0701" + "90" * 12 + "ebfe").ljust(132, b"\0")
    with machine(tmp_path, code.hex()) as p, start(p, tmp_path) as d:
        d.step(2)
        assert d.registers()["ip"] == "0105"

        def forbidden(*args, **kwargs):
            pytest.fail("Refused substitution attempted a guest write")

        monkeypatch.setattr(d.probe, "write_memory", forbidden)
        monkeypatch.setattr(d.probe, "write_registers", forbidden)
        for patch in (
                "8ed8", "1f", "c5068001", "c4068001",  # segment loads
                "8ee0", "668cd8", "2e1e", "678c03",  # FS load or prefixed segment source
                "67678b03", "2667368b03", "6766a3fdff0000", "67a380010100",
                "67a380020000", "67a305010000", "8c060501", "06",  # outside, self, self, stack
                "67a380010000", "8c068001",  # guarded destination
                "67ff33", "67a5", "67d1e3", "67e2fd", "678bc0"):  # non-scalar or no memory
            d.layer_patch(patch, "1000:0105", kind="execute", expected_hex="90" * (len(patch) // 2),
                          data_hex=patch)
            if patch in ("67a380010000", "8c068001"):
                d.layer_patch("guard" + patch, "1000:0181", kind="execute", expected_hex="00", data_hex="90")
            before = d.status()
            with pytest.raises(UnqualifiedBoundary, match="substitution"):
                d.step()
            after = d.status()
            for key in ("state_seq", "stop_seq", "cs_ip", "icount"):
                assert after[key] == before[key], patch
            assert d.memory("1000:0100", length=len(code))["hex"] == code.hex()
            d.layers([])


@native
def test_inconsistent_source_cache_refuses_store_and_post_edit_drift_closes(tmp_path, monkeypatch):
    code = bytes.fromhex("90909090 ebfe").ljust(132, b"\0")
    with machine(tmp_path, code.hex()) as p, start(p, tmp_path) as d:
        d.layer_patch("store ES", "1000:0100", kind="execute", expected_hex="90909090", data_hex="8c068001")
        before = d.status()
        read = d.probe.registers
        corrupt_before = True

        def inconsistent(*args, **kwargs):
            raw = read(*args, **kwargs)
            if corrupt_before or raw["state_seq"] != before["state_seq"]:
                raw["system"]["segments"]["es"]["attr"] = "4093"
            return raw

        monkeypatch.setattr(d.probe, "registers", inconsistent)
        with pytest.raises(UnqualifiedBoundary, match="cache"):
            d.step()
        assert d.status()["state_seq"] == before["state_seq"]
        assert d.memory("1000:0180", length=2)["hex"] == "0000"
        corrupt_before = False
        with pytest.raises(RustDOSProbeError, match="segment cache"):
            d.step()
        assert d.closed and not p._live_debuggers
