"""Far call stacks and pointer halves in a relocated DOS executable."""
import os
from struct import unpack

import pytest

from fdisbull.project import Project
from test_rust_dos_far import _mz

REFERENCE = os.environ.get("FDISBULL_DOSBOX")
NATIVE = os.environ.get("FDISBULL_NATIVE_RUST_DOS_BIN")
STOCK = os.environ.get("RUST_DOS_BIN")
# Callee CS relative to the load segment, next IP, SP and saved return IP.
STOPS = [(2, 0, 0xfa, 5), (0, 5, 0xfe, 5), (4, 0, 0xfa, 11),
         (5, 0, 0xfa, 11), (0, 11, 0x100, 11)]


def _collect(d, view):
    base = int(d.registers()["cs"], 16)
    assert base != 0x1000
    stack = d.breakpoint("1000:00fa", access="rw", length=4, view=view)
    pointer = d.breakpoint("1000:0060", access="r", length=8, view=view)
    seen = []
    for index, expected in enumerate(STOPS):
        hit = d.run(timeout_ms=10000)
        assert hit["outcome"] == "breakpoint"
        regs = d.registers()
        ip, cs = unpack("<HH", bytes.fromhex(d.memory("1000:00fa", length=4)["hex"]))
        row = (int(regs["cs"], 16) - base, int(regs["ip"], 16),
               int(regs["general"]["esp"], 16) & 0xffff, ip)
        assert row == expected and cs == base
        seen.append(row)
        if view != "native":
            continue
        watch = hit["native_data_watch"]
        assert watch["verified"] and watch["steps"] == [1, 2, 2, 1, 1][index]
        assert hit["access_view"] == "native"
        expected_points = [[0], [0], [0, 1], [1], [0]][index]
        assert [r["index"] for r in watch["matches"]] == expected_points
        assert hit["stop_reason"]["breakpoint_ids"] == [
            (stack, pointer)[i]["breakpoint_id"] for i in expected_points]
        for item in watch["matches"]:
            transfer = item["hit"]["transfer"]
            assert transfer["width"] == 2
            assert transfer["order"] == 0
            if item["index"] == 0:
                call = index in (0, 2)
                offset, value = (0xfc, base) if call else (0xfa, ip)
                assert (item["hit"]["reads"], item["hit"]["writes"]) == ((0, 2) if call else (2, 0))
            else:
                # The indirect handler reads the selector before the offset.
                offset, value = (0x62, base + 4) if index == 2 else (0x66, base + 5)
                assert (item["hit"]["reads"], item["hit"]["writes"]) == (2, 0)
            assert transfer["linear"] == base * 16 + offset
            assert transfer["value"] == value
    return seen


@pytest.mark.skipif(not REFERENCE, reason="requires FDISBULL_DOSBOX")
@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize("real_mode", [True, False])
def test_compare_relocated_intersegment_ranges(tmp_path, native, real_mode):
    executable = NATIVE if native else STOCK
    if not executable:
        pytest.skip("requires FDISBULL_NATIVE_RUST_DOS_BIN" if native else "requires RUST_DOS_BIN")
    game = tmp_path / "guest"
    game.mkdir()
    path = game / "FAR.EXE"
    path.write_bytes(_mz())
    with Project.create(tmp_path / "far.fdb", path, load_segment=0x1000) as project:
        project.analyze()
        with project.debugger(REFERENCE, game, backend="dosbox") as ref:
            expected = _collect(ref, "static")
        with project.debugger(executable, game, backend="rust-dos", deterministic=True,
                              real_mode=real_mode, native_extensions=native) as d:
            if native:
                assert d._native_feature("run_data_far16_v1")
            assert _collect(d, "native" if native else "instruction") == expected
