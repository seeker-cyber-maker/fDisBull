"""The lookup index is the old AL, while the result replaces only AL."""
import os

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from test_rust_dos_access import machine as machine


XLAT = bytes.fromhex(
    "66bb4001aabb 66b803774433 f9 d7 2ed7 26d7 36d7 3ed7 ebfe"
).ljust(64, b"\0") + bytes([3, 0, 4, 2, 1])


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires both DOS backends")
@pytest.mark.parametrize("real_mode", [False, True])
def test_paired_table_reads_preserve_other_register_bytes(tmp_path, real_mode):
    game = tmp_path / "guest"
    game.mkdir()
    path = game / "TABLE.COM"
    path.write_bytes(XLAT)
    with Project.create(tmp_path / "table.fdb", path, image="com") as p:
        p.analyze()
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            exe = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with p.debugger(exe, game, backend=backend, deterministic=rust, real_mode=rust and real_mode) as d:
                d.breakpoint("1000:0140", access="r", length=5, view="instruction" if rust else "static")
                prior = 3
                for ip, value, segment in [(0x10e, 2, "ds"), (0x110, 4, "cs"), (0x112, 1, "es"),
                                            (0x114, 0, "ss"), (0x116, 3, "ds")]:
                    hit = d.run(timeout_ms=10000)
                    assert hit["outcome"] == "breakpoint"
                    regs = d.registers()
                    assert int(regs["instruction_pointer"], 16) == ip
                    assert int(regs["general"]["eax"], 16) == 0x33447700 + value
                    assert int(regs["general"]["ebx"], 16) == 0xbbaa0140
                    assert d.memory("1000:0140", length=5)["hex"] == "0300040201"
                    if rust:
                        op, = hit["stop_reason"]["data_accesses"]
                        assert op["mnemonic"] == "XLATB" and op["access"] == "r"
                        assert op["offset"] == 0x140 + prior and op["segment"] == segment
                        assert op["before_hex"] == op["after_hex"] == f"{value:02x}"
                        assert op["eflags_before"] == op["eflags_after"] and op["eflags_after"] & 1
                    prior = value


@pytest.mark.parametrize("machine", [
    bytes.fromhex(hexcode + " ebfe") for hexcode in (
        "bbffff b001 d7", "67 d7", "64 d7", "66 d7", "f3 d7", "2e 36 d7")
], indirect=True)
def test_reject_unqualified_table_access_before_lookup(machine):
    machine.breakpoint("1000:0100", access="r")
    with pytest.raises(UnqualifiedBoundary):
        machine.run()
    assert machine.registers()["ip"] == ("0105" if machine._expected_image()[0] == 0xbb else "0100")


@pytest.mark.parametrize("machine", [
    bytes.fromhex("bb0001 b006 90 42 ebfe")
], indirect=True)
def test_xlat_substitution_reads_the_original_code_byte(machine):
    machine.layer_patch("table", "1000:0105", kind="execute", expected_hex="9042", data_hex="d740")
    machine.breakpoint("1000:0106", access="r", view="layered")
    hit = machine.run()
    access = hit["stop_reason"]["data_access"]
    assert access["mnemonic"] == "XLATB" and access["before_hex"] == "42"
    assert access["native_fetch"] is False and hit["native_steps"] == 2
    assert machine.registers()["ax"] == "0042"
