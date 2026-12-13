"""Check the end of a whole REP operation, including destination bytes that do not change."""
import os

import iced_x86 as ix
import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from fdisbull.rust_dos_strings import string_plan
from test_rust_dos_access import machine as machine


COPY = bytes.fromhex(
    "be 4001 bf 4801 66 b9 0300cdab fc f3 a4 "   # MOVSB x3 to unchanged destination
    "bf 4a01 b9 0200 b8 3412 fd f3 ab "          # STOSW x2, decreasing DI
    "be 4201 bf 4a01 b9 0200 f3 a5 ebfe"        # MOVSW x2, also decreasing
).ljust(0x40, b"\0") + b"ABCD....ABCx"


@pytest.mark.parametrize("machine", [COPY], indirect=True)
def test_repeated_matches_both_ranges_and_preserves_high_ecx(machine):
    points = [machine.breakpoint("1000:0149", access="w", view="instruction"),
              machine.breakpoint("1000:0142", access="r"),
              machine.breakpoint("1000:0141", access="rw", length=10)]
    keys = [p["breakpoint_id"] for p in points]
    first = machine.run(timeout_ms=5000)["stop_reason"]
    assert first["matched_operand_indices"] == {keys[0]: [1], keys[1]: [0], keys[2]: [0, 1]}
    operand = first["data_access"]
    assert operand["repeat_count"] == 3 and operand["length"] == 3
    assert operand["direction"] == "ascending" and operand["stop_unit"] == "instruction"
    assert operand["before_hex"] == operand["after_hex"] == "414243"
    assert int(machine.registers()["ecx"], 16) == 0xabcd0000
    for name, data in [("STOSW", "34123412"), ("MOVSW", "41424344")]:
        stop = machine.run(timeout_ms=5000)["stop_reason"]
        operand = stop["data_access"]
        assert operand["mnemonic"] == name and operand["after_hex"] == data
        assert operand["element_width"] == 2 and operand["repeat_count"] == 2
        assert operand["direction"] == "descending"
        assert operand["first_offset"] == 0x14a and operand["offset"] == 0x148
        assert int(machine.registers()["edi"], 16) == 0x146
        assert int(machine.registers()["ecx"], 16) == 0xabcd0000


@pytest.mark.parametrize("machine", [
    bytes.fromhex(setup + " f3 " + op + " ebfe") for setup, op in (
        ("b9 0101", "ac"), ("b9 0101", "aa"), ("b9 8100", "ab"),
        ("b9 0300 be 4001 bf 4101", "a4"), ("b9 0300 bf feff", "aa"),
        ("fd b9 0300 bf 0100", "ab"), ("b9 8100", "ad"),
        ("fd b9 0300 be 0200", "ac"), ("b9 0200 be fdff", "ad"),
    )
], indirect=True)
def test_repeated_refuses_before_dispatch(machine):
    machine.breakpoint("1000:0100", access="rw")
    with pytest.raises(UnqualifiedBoundary):
        machine.run(timeout_ms=5000)
    assert int(machine.registers()["ip"], 16) == 0x100 + len(machine._expected_image()) - 4


def _match_slices(reference, whole, elements, restart_pcs):
    # A DOSBox-X CPU slice can stop before the final element. Compare
    # every observed intermediate state and require all completed operations.
    assert [row for row in reference if row[0] not in restart_pcs] == whole
    cursor = 0
    for row in reference:
        cursor = elements.index(row, cursor) + 1
    assert cursor == len(elements)


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires RUST_DOS_BIN and FDISBULL_DOSBOX")
def test_paired_rep_copy_fill_and_backwards_copy(tmp_path):
    game = tmp_path / "guest"
    game.mkdir()
    target = game / "REPEAT.COM"
    target.write_bytes(COPY)
    with Project.create(tmp_path / "rep.fdb", target, image="com") as project:
        project.analyze()
        trials = []
        for view in ("static", "instruction", "rep-element"):
            backend = "dosbox" if view == "static" else "rust-dos"
            rust = backend == "rust-dos"
            path = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(path, game, backend=backend, deterministic=rust) as d:
                d.breakpoint("1000:0148", access="w", length=4, view=view)
                trial = []
                for _ in range(7):
                    assert d.run(timeout_ms=10000)["outcome"] == "breakpoint"
                    regs = d.registers()
                    trial.append((int(regs["instruction_pointer"], 16),
                                  *(int(regs["general"][k], 16) for k in ("ecx", "esi", "edi")),
                                  d.memory("1000:0148", length=4)["hex"]))
                    if trial[-1][0] == 0x126:
                        break
                trials.append(trial)
        reference, whole, elements = trials
        assert elements == [
            (0x10d, 0xabcd0002, 0x141, 0x149, "41424378"),
            (0x10d, 0xabcd0001, 0x142, 0x14a, "41424378"),
            (0x10f, 0xabcd0000, 0x143, 0x14b, "41424378"),
            (0x119, 0xabcd0001, 0x143, 0x148, "41423412"),
            (0x11b, 0xabcd0000, 0x143, 0x146, "34123412"),
            (0x124, 0xabcd0001, 0x140, 0x148, "34124344"),
            (0x126, 0xabcd0000, 0x13e, 0x146, "41424344")]
        assert whole == [elements[i] for i in (2, 4, 6)]
        _match_slices(reference, whole, elements, {0x10d, 0x119, 0x124})


SEARCH = bytes.fromhex(
    "be4001 bf4801 b90500 fc f3a6 "  # equal A,B then C != D, leaving two
    "bf4c01 b90500 b044 fd f2ae "    # descending search through E, F, D
    "fc be4001 bf4801 a7 af ebfe"    # CMPSW and SCASW
).ljust(0x40, b"\0") + b"ABCXY...ABDFE"


@pytest.mark.parametrize("machine", [SEARCH], indirect=True)
def test_repeated_comparisons_exclude_unvisited_bytes(machine):
    ignored = machine.breakpoint("1000:0143", access="r")
    seen = machine.breakpoint("1000:014a", access="r")
    stop = machine.run(timeout_ms=5000)["stop_reason"]
    assert stop["breakpoint_ids"] == [seen["breakpoint_id"]]
    assert ignored["breakpoint_id"] not in stop["matched_operand_indices"]
    left, right = stop["data_accesses"]
    assert left["before_hex"] == "414243" and right["before_hex"] == "414244"
    assert left["repeat_count"] == 3 and left["requested_count"] == 5
    assert left["eflags_after"] & 0x8d5 == 0x095
    assert int(machine.registers()["ecx"], 16) == 2
    scan = machine.run(timeout_ms=5000)["stop_reason"]["data_access"]
    assert scan["mnemonic"] == "SCASB" and scan["first_offset"] == 0x14c
    assert scan["length"] == 3 and scan["offset"] == 0x14a
    assert scan["before_hex"] == b"DFE".hex() and scan["eflags_after"] & 0x8d5 == 0x44
    assert int(machine.registers()["edi"], 16) == 0x149
    machine.breakpoint("1000:0148", access="r", length=4)
    for name in ("CMPSW", "SCASW"):
        result = machine.run(timeout_ms=5000)["stop_reason"]
        assert result["data_access"]["mnemonic"] == name
        assert all(a["access"] == "r" and not a["changed"] for a in result["data_accesses"])


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires RUST_DOS_BIN and FDISBULL_DOSBOX")
def test_paired_conditional_scans(tmp_path):
    game = tmp_path / "guest"
    game.mkdir()
    target = game / "SCAN.COM"
    target.write_bytes(SEARCH)
    with Project.create(tmp_path / "scan.fdb", target, image="com") as project:
        project.analyze()
        trials = []
        for view in ("static", "instruction", "rep-element"):
            backend = "dosbox" if view == "static" else "rust-dos"
            rust = backend == "rust-dos"
            path = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(path, game, backend=backend, deterministic=rust) as d:
                d.breakpoint("1000:0148", access="r", length=5, view=view)
                trial = []
                for _ in range(8):
                    assert d.run(timeout_ms=10000)["outcome"] == "breakpoint"
                    regs = d.registers()
                    trial.append((int(regs["instruction_pointer"], 16),
                                  *(int(regs["general"][k], 16) & 0xffff for k in ("ecx", "esi", "edi"))))
                    if trial[-1][0] == 0x120:
                        break
                trials.append(trial)
        reference, whole, elements = trials
        assert elements == [
            (0x10a, 4, 0x141, 0x149), (0x10a, 3, 0x142, 0x14a), (0x10c, 2, 0x143, 0x14b),
            (0x115, 4, 0x143, 0x14b), (0x115, 3, 0x143, 0x14a), (0x117, 2, 0x143, 0x149),
            (0x11f, 2, 0x142, 0x14a), (0x120, 2, 0x142, 0x14c)]
        assert whole == [elements[i] for i in (2, 5, 6, 7)]
        _match_slices(reference, whole, elements, {0x10a, 0x115})


LOADS = bytes.fromhex(
    "66 b8 99887766 66 be 8001aaaa 66 b9 0300cdab fc f3ac "
    "be8501 b90300 fd f3ac be8001 b90300 fc f3ad be8401 b90300 fd f3ad ebfe"
).ljust(0x80, b"\0") + b"ABCDEF"

EMPTY = bytes.fromhex(
    "66 b8 99887766 66 be 8001aaaa 66 bf 8401bbbb 66 b9 0000cdab fd "
    "f3a4 f3a5 f3aa f3ab f3ac f3ad f3a6 f2a7 f2ae f3af "
    "a38801 ebfe"  # A native store after all ten empty strings.
).ljust(0x80, b"\0") + b"ABCDEFGH\0\0"


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires RUST_DOS_BIN and FDISBULL_DOSBOX")
@pytest.mark.parametrize("program", [pytest.param(LOADS, id="loads"), pytest.param(EMPTY, id="empty")])
def test_paired_repeated_loads_and_empty_strings(tmp_path, program):
    game = tmp_path / "guest"
    game.mkdir()
    target = game / "LOADS.COM"
    target.write_bytes(program)
    with Project.create(tmp_path / "loads.fdb", target, image="com") as project:
        project.analyze()
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            path = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(path, game, backend=backend, deterministic=rust) as d:
                d.breakpoint("1000:0180", access="rw", length=len(program)-0x80,
                             view="instruction" if rust else "static")
                if program == EMPTY:
                    hit = d.run(timeout_ms=10000)
                    assert hit["outcome"] == "breakpoint"
                    regs = d.registers()
                    assert int(regs["instruction_pointer"], 16) == 0x130
                    assert [int(regs["general"][key], 16) for key in ("eax", "ecx", "esi", "edi")] == [
                        0x66778899, 0xabcd0000, 0xaaaa0180, 0xbbbb0184]
                    assert d.memory("1000:0180", length=10)["hex"] == b"ABCDEFGH\x99\x88".hex()
                    if rust:
                        assert hit["steps"] == 16
                        assert hit["stop_reason"]["data_access"]["mnemonic"] == "MOV"
                    continue
                for ip, si, values, direction, data in [
                    (0x115, 0x183, [0x8841, 0x8842, 0x8843], "ascending", b"ABC"),
                    (0x11e, 0x182, [0x8846, 0x8845, 0x8844], "descending", b"DEF"),
                    (0x127, 0x186, [0x4241, 0x4443, 0x4645], "ascending", b"ABCDEF"),
                    (0x130, 0x17e, [0x4645, 0x4443, 0x4241], "descending", b"ABCDEF"),
                ]:
                    stride = len(data) // 3 * (1 if direction == "ascending" else -1)
                    remaining = 3
                    while remaining:
                        hit = d.run(timeout_ms=10000)
                        assert hit["outcome"] == "breakpoint"
                        regs = d.registers()
                        count = int(regs["general"]["ecx"], 16) - 0xabcd0000
                        assert 0 <= count < remaining
                        assert int(regs["instruction_pointer"], 16) == (ip - 2 if count else ip)
                        assert int(regs["general"]["esi"], 16) == 0xaaaa0000 + si - stride * count
                        assert int(regs["general"]["eax"], 16) == 0x66770000 + values[2 - count]
                        if rust:
                            assert count == 0
                        remaining = count
                    if rust:
                        op, = hit["stop_reason"]["data_accesses"]
                        assert op["access"] == "r" and op["segment"] == "ds"
                        assert op["repeat_count"] == 3 and op["direction"] == direction
                        assert op["before_hex"] == op["after_hex"] == data.hex()

@pytest.mark.parametrize("code", ["f2ac", "f2ad", "67f3ac", "6666f3ad", "f3f3ac", "2636f3ad"])
def test_empty_count_does_not_bypass_prefix_checks(code):
    data = bytes.fromhex(code)
    raw = dict(cr0="00000000", system=dict(mode="real", code32=False))
    regs = dict(eip=0, eflags=2, ecx=0)
    with pytest.raises(UnqualifiedBoundary, match="prefix"):
        string_plan(None, ix.Decoder(16, data).decode(), data, regs, raw)


@pytest.mark.parametrize("code", [
    "f3ac", "f3ad", "f3a4", "f3ab", "f3a7", "f2ae",
    "66f3ad", "f366a5", "66f3ab", "f266a7", "66f3af",
])
def test_empty_count_never_queries_memory(code):
    data = bytes.fromhex(code)
    raw = dict(cr0="00000000", system=dict(mode="real", code32=False))
    regs = dict(eip=0, eflags=0x446, ecx=0xabcd0000, eax=0x12345678, esi=0xffff, edi=0xffff)
    assert string_plan(None, ix.Decoder(16, data).decode(), data, regs, raw) == ([], dict(regs, eip=len(data)))
