"""Single string access checks on an authored COM and closed failure cases."""
import os

import iced_x86 as ix
import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from fdisbull.rust_dos_strings import string_plan
from test_rust_dos_access import machine as machine


PROGRAM = bytes.fromhex(
    "66 b8 99887766 66 be 4001aaaa 66 bf 4801bbbb "
    "fc a5 a4 fd ac aa ad ab ebfe"
).ljust(0x40, b"\0") + bytes.fromhex("11223344 00000000 11220000")


@pytest.mark.parametrize("machine", [PROGRAM], indirect=True)
def test_copy_operands_and_reverse_load_store(machine):
    points = [
        machine.breakpoint("1000:0149", access="w", view="instruction"),
        machine.breakpoint("1000:0140", access="r"),
        machine.breakpoint("1000:0140", access="rw", length=12),
    ]
    ids = [point["breakpoint_id"] for point in points]
    first = machine.run(timeout_ms=5000)["stop_reason"]
    assert first["breakpoint_ids"] == ids
    assert first["matched_operand_indices"] == {ids[0]: [1], ids[1]: [0], ids[2]: [0, 1]}
    src, dest = first["data_accesses"]
    assert first["data_access"] == dest
    assert (src["segment"], src["offset"], src["access"]) == ("ds", 0x140, "r")
    assert (dest["segment"], dest["offset"], dest["access"]) == ("es", 0x148, "w")
    for operand in (src, dest):
        assert operand["mnemonic"] == "MOVSW" and not operand["hardware_bus_observed"]
        assert operand["before_hex"] == operand["after_hex"] == "1122"
        assert not operand["changed"]
    for name, result, si, di, eax in [
        ("MOVSB", "33", 0x143, 0x14B, 0x66778899),
        ("LODSB", "44", 0x142, 0x14B, 0x66778844),
        ("STOSB", "44", 0x142, 0x14A, 0x66778844),
        ("LODSW", "3344", 0x140, 0x14A, 0x66774433),
        ("STOSW", "3344", 0x140, 0x148, 0x66774433),
    ]:
        hit = machine.run(timeout_ms=5000)["stop_reason"]
        operand = hit["data_accesses"][-1]
        assert operand["mnemonic"] == name and operand["after_hex"] == result
        regs = machine.registers()
        assert int(regs["esi"], 16) == 0xAAAA0000 + si
        assert int(regs["edi"], 16) == 0xBBBB0000 + di
        assert int(regs["eax"], 16) == eax


@pytest.mark.parametrize("code", [
    "f3 ac", "f2 aa", "26 ac", "67 ad", "66 66 a5", "f3 fc", "67 66 a7", "67 ae",
])
def test_rejects_unqualified_variants(code):
    data = bytes.fromhex(code)
    with pytest.raises(UnqualifiedBoundary):
        string_plan(None, ix.Decoder(16, data).decode(), data, {}, {})


@pytest.mark.parametrize("machine", [
    bytes.fromhex(code + " ebfe") for code in (
        "be ffff ac", "bf feff ab", "fd be 0100 ad", "be 4001 bf 4101 a5",
    )
], indirect=True)
def test_wrap_or_overlap_stops_before_string_dispatch(machine):
    machine.breakpoint("1000:0100", access="rw", view="instruction")
    with pytest.raises(UnqualifiedBoundary):
        machine.run(timeout_ms=5000)
    assert machine.status()["paused"]
    assert int(machine.registers()["ip"], 16) == 0x100 + len(machine._expected_image()) - 3


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires RUST_DOS_BIN and FDISBULL_DOSBOX")
def test_paired_unchanged_copy_and_reverse_stores(tmp_path):
    game = tmp_path / "guest"
    game.mkdir()
    path = game / "STRINGS.COM"
    path.write_bytes(PROGRAM)
    with Project.create(tmp_path / "paired.fdb", path, image="com") as project:
        project.analyze()
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            executable = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(executable, game, backend=backend, deterministic=rust) as d:
                d.breakpoint("1000:0148", access="w", length=4, view="instruction" if rust else "static")
                for ip, contents in [(0x114, "11220000"), (0x115, "11223300"),
                                     (0x118, "11223344"), (0x11A, "11223344")]:
                    assert d.run(timeout_ms=10000)["outcome"] == "breakpoint"
                    assert int(d.registers()["instruction_pointer"], 16) == ip
                    assert d.memory("1000:0148", length=4)["hex"] == contents
