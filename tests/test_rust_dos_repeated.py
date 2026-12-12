"""Check the end of a whole REP operation, including destination bytes that do not change."""
import os

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_boundary import UnqualifiedBoundary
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
        ("b9 0000", "aa"), ("b9 0101", "aa"), ("b9 8100", "ab"),
        ("b9 0300 be 4001 bf 4101", "a4"), ("b9 0300 bf feff", "aa"),
        ("fd b9 0300 bf 0100", "ab"), ("b9 0300", "ac"),
    )
], indirect=True)
def test_repeated_refuses_before_dispatch(machine):
    machine.breakpoint("1000:0100", access="rw")
    with pytest.raises(UnqualifiedBoundary):
        machine.run(timeout_ms=5000)
    assert int(machine.registers()["ip"], 16) == 0x100 + len(machine._expected_image()) - 4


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
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            path = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(path, game, backend=backend, deterministic=rust) as d:
                d.breakpoint("1000:0149", access="w", view="instruction" if rust else "static")
                trial = []
                for _ in range(3):
                    assert d.run(timeout_ms=5000)["outcome"] == "breakpoint"
                    regs = d.registers()
                    trial.append((int(regs["instruction_pointer"], 16),
                                  *(int(regs["general"][k], 16) for k in ("ecx", "esi", "edi")),
                                  d.memory("1000:0148", length=4)["hex"]))
                trials.append(trial)
        assert trials[0] == trials[1]
        assert [row[-1] for row in trials[0]] == ["41424378", "34123412", "41424344"]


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
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            path = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(path, game, backend=backend, deterministic=rust) as d:
                d.breakpoint("1000:0148", access="r", length=5, view="instruction" if rust else "static")
                trial = []
                for _ in range(4):
                    assert d.run(timeout_ms=5000)["outcome"] == "breakpoint"
                    regs = d.registers()
                    trial.append((int(regs["instruction_pointer"], 16),
                                  *(int(regs["general"][k], 16) & 0xffff for k in ("ecx", "esi", "edi"))))
                trials.append(trial)
        assert trials[0] == trials[1]
        assert [row[1] for row in trials[0]] == [2, 2, 2, 2]
