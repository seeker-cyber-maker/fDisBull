"""Operand-size overrides on DOS strings, with 16-bit SI, DI and CX."""
import os

import iced_x86 as ix
import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from fdisbull.rust_dos_strings import string_form, string_plan
from test_rust_dos_access import machine as machine


PAIRED = pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                            reason="requires paired DOS debuggers")
# Both prefix orders. High register halves are nonzero, every source has
# identical low 16 bits, and the first unequal CMPSD sets CF, OF and SF.
CODE = bytes.fromhex(
    "66be8001aaaa 66bfa001bbbb 66b90600cccc 66b811223344 fc f9 "
    "f366a5 be8001 b90300 66f3ad bfa001 b90200 f366ab "
    "be8001 bfa001 b90600 66f3a7 fd bfb401 b90600 f266af fc "
    "be8001 bfb801 66a5 66ad 66ab be8001 bfa001 66a7 66af"
)
DATA = bytes.fromhex("11000000 11000040 11000080 11000020 11000010 11000030")
PROGRAM = (CODE + b"\xeb\xfe").ljust(128, b"\0") + DATA.ljust(64, b"\0")
REPEATED = {0x11a, 0x123, 0x12c, 0x138, 0x142}


def _trial(project, game, mode, cuts=None):
    rust = mode != "dosbox"
    exe = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
    view = "rep-boundary" if cuts else ("instruction" if rust else "static")
    with project.debugger(exe, game, backend="rust-dos" if rust else "dosbox",
                          deterministic=rust, real_mode=mode == "real") as d:
        options = dict(rep_boundaries=cuts) if cuts else {}
        d.breakpoint("1000:0180", length=64, access="rw", view=view, **options)
        rows = []
        for _ in range(32):
            result = d.run(timeout_ms=10000)
            assert result["outcome"] == "breakpoint"
            regs = d.registers()
            ip = int(regs["instruction_pointer"], 16)
            values = tuple(int(regs["general"][k], 16) for k in ("eax", "ecx", "esi", "edi"))
            flags = int(regs["flags"], 16) & 0xcd5
            rows.append((ip, values, flags, d.memory("1000:01a0", length=32)["hex"]))
            if rust:
                access = result["stop_reason"]["data_access"]
                assert access["mnemonic"] in ("MOVSD", "LODSD", "STOSD", "CMPSD", "SCASD")
                assert access["native_fetch"] and not access["hardware_bus_observed"]
                assert access["eflags_after"] & 0xcd5 == flags
                if len(bytes.fromhex(access["execution_bytes"])) == 3:
                    assert access["element_width"] == 4
                    assert access["length"] == 4 * access["repeat_count"]
                else:
                    assert access["length"] == 4
                if ip in REPEATED:
                    restart, = result["rep_restarts"]
                    assert not restart["native_restart"] and not restart["timing_reproduced"]
                    assert restart["remaining_cx"] == values[1] & 0xffff
                    assert restart["restart_ip"] == ip
                    assert result["stop"]["registers_stage"] == "after-REP-group-and-paused-restart"
            if ip == 0x100 + len(CODE):
                return rows
        pytest.fail("Missing final dword access")


@PAIRED
def test_paired_all_dword_forms_and_cx_boundaries(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    path = game / "DWORD.COM"
    path.write_bytes(PROGRAM)
    with Project.create(tmp_path / "dword.fdb", path, image="com") as project:
        project.analyze()
        reference = _trial(project, game, "dosbox")
        cuts = [dict(address=f"1000:{ip:04x}", remaining_cx=values[1] & 0xffff)
                for ip, values, _, _ in reference if ip in REPEATED]
        completed = [(ip, values[1], flags) for ip, values, flags, _ in reference if ip not in REPEATED]
        assert completed[:5] == [(0x11d, 0xcccc0000, 1), (0x126, 0xcccc0000, 1),
                                 (0x12f, 0xcccc0000, 1), (0x13b, 0xcccc0005, 0x885),
                                 (0x145, 0xcccc0002, 0x444)]
        assert reference[-1][1] == (0x40000011, 0xcccc0002, 0xaaaa0184, 0xbbbb01a8)
        assert reference[-1][3] == "1100008011000080110000801100002011000010110000301100000011000040"
        for mode in ("real", "v86"):
            assert _trial(project, game, mode, cuts) == reference


@pytest.mark.parametrize("machine", [
    bytes.fromhex("66bf9401bbbb 66b90600cccc 66b811000080 fd 66f2af ebfe").ljust(128, b"\0") + DATA
], indirect=True)
def test_descending_search_cuts_before_match_only(machine):
    def arm(counts):
        cuts = [dict(address="1000:0113", remaining_cx=c) for c in counts]
        return machine.breakpoint("1000:0180", length=24, access="r", view="rep-boundary", rep_boundaries=cuts)

    with pytest.raises(ValueError, match="out-of-range"):
        arm([64])
    arm([4, 2, 1])
    first = machine.run(timeout_ms=10000)
    restart, = first["rep_restarts"]
    assert (restart["executed"], restart["remaining_cx"], restart["restart_ip"]) == (2, 4, 0x113)
    access = first["stop_reason"]["data_access"]
    assert access["direction"] == "descending" and access["repeat"] == "repne"
    assert access["offset"] == 0x190 and access["before_hex"] == DATA[16:].hex()
    assert access["eflags_after"] & 0x440 == 0x400
    final = machine.run(timeout_ms=10000)
    assert not final["rep_restarts"]
    access = final["stop_reason"]["data_access"]
    assert access["offset"] == 0x188 and access["before_hex"] == DATA[8:16].hex()
    assert access["requested_count"] == 4 and access["repeat_count"] == 2
    assert access["eflags_after"] & 0x440 == 0x440
    assert int(machine.registers()["ecx"], 16) == 0xcccc0002
    assert int(machine.registers()["edi"], 16) == 0xbbbb0184
    assert int(machine.registers()["ip"], 16) == 0x116


@pytest.mark.parametrize("machine", [bytes.fromhex("bf0801 b90200 f366ab ebfe")], indirect=True)
def test_partial_store_cannot_overwrite_third_instruction_byte(machine):
    machine.breakpoint("1000:0108", access="w", view="rep-element")
    with pytest.raises(UnqualifiedBoundary, match="overwrite"):
        machine.run(timeout_ms=5000)
    assert int(machine.registers()["ip"], 16) == 0x106
    assert int(machine.registers()["ecx"], 16) & 0xffff == 2
    assert machine.memory("1000:0106", length=3)["hex"] == "f366ab"


@pytest.mark.parametrize("machine", [bytes.fromhex(
    "66b90000cccc beffff bfffff f9 fd f366a5 66f3ad f366ab f366a7 66f2af fc be8001 66ad ebfe"
).ljust(128, b"\0") + DATA], indirect=True)
def test_zero_count_no_access_even_at_invalid_indexes(machine):
    machine.breakpoint("1000:0180", length=4, access="rw", view="instruction")
    hit = machine.run(timeout_ms=10000)
    assert hit["stop_reason"]["data_access"]["mnemonic"] == "LODSD"
    regs = machine.registers()
    assert int(regs["ecx"], 16) == 0xcccc0000
    assert int(regs["edi"], 16) & 0xffff == 0xffff
    assert int(regs["eax"], 16) == 0x11
    assert int(regs["eflags"], 16) & 0x401 == 1


@pytest.mark.parametrize("encoded", [
    "6666a5", "6666a7", "6667a7", "f266a5", "66f2ab", "f366a4", "f36666af",
    "f3f366ad", "66f266a7", "262e66a5", "6766af", "66fc", "66fd",
])
def test_reject_unqualified_dword_variants(encoded):
    data = bytes.fromhex(encoded)
    assert string_form(data) is None
    with pytest.raises(UnqualifiedBoundary):
        string_plan(None, ix.Decoder(16, data).decode(), data, {}, {})


@pytest.mark.parametrize("machine", [bytes.fromhex(code + " ebfe") for code in (
    "befcff 66ad", "fd bf0300 66af", "b94100 be8001 66f3ad",
    "be8001 bf8301 b90200 f366a5", "bf0000 fd 66ab",
)], indirect=True)
def test_out_of_range_or_overlap_stays_before_dispatch(machine):
    machine.breakpoint("1000:0100", access="rw")
    with pytest.raises(UnqualifiedBoundary, match="wraps|Overlapping|256 bytes"):
        machine.run(timeout_ms=5000)
    assert machine.status()["paused"]
    offset = int(machine.registers()["ip"], 16) - 0x100
    assert machine._expected_image()[offset:] in (
        bytes.fromhex("66ad ebfe"), bytes.fromhex("66af ebfe"), bytes.fromhex("66f3ad ebfe"),
        bytes.fromhex("f366a5 ebfe"), bytes.fromhex("66ab ebfe"))


@PAIRED
def test_layered_dword_copy_and_search(tmp_path):
    game = tmp_path / "guest"
    game.mkdir()
    path = game / "LAYER.COM"
    intro = bytes.fromhex("be8001 bfa001 b90300")
    patch = bytes.fromhex("f366a5 bfa001 b90300 66b811000040 66f2af")
    base = b"\x90" * len(patch)
    end = 0x100 + len(intro) + len(base)
    path.write_bytes((intro + base + b"\xeb\xfe").ljust(128, b"\0") + DATA.ljust(64, b"\0"))
    with Project.create(tmp_path / "layers.fdb", path, image="com") as project:
        project.analyze()
        layer = project.debug_layer("dword strings", kind="execute", patches=[
            dict(address="1000:0109", expected_hex=base.hex(), data_hex=patch.hex())])["layer"]
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            binary = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(binary, game, backend=backend, deterministic=rust) as d:
                d.layers([layer])
                d.breakpoint(f"1000:{end:04x}", view="execute")
                hit = d.run(timeout_ms=10000)
                assert hit["outcome"] == "breakpoint"
                assert d.memory("1000:0109", length=len(base))["hex"] == base.hex()
                assert d.memory("1000:01a0", length=12)["hex"] == DATA[:12].hex()
                regs = d.registers()["general"]
                assert [int(regs[k], 16) & 0xffff for k in ("esi", "edi", "ecx")] == [0x18c, 0x1a8, 1]
                if rust:
                    copy, *_, scan = hit["substitutions"]
                    assert not copy["native_fetch"] and not scan["native_fetch"]
                    assert copy["guest_ram_bytes_written"] == 12
                    assert scan["data_accesses"][0]["repeat_count"] == 2
