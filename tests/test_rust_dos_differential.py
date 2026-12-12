"""Differential observations of one MZ under two independently launched DOS backends."""
import os
from struct import pack

import pytest

from fdisbull.project import Project
from test_dos_loader import mz_file


CODE = bytes.fromhex(
    "0e 1f eb 1c 90 90 "    # DS = CS, jump to startup at 0020h
    "66 b8 11 11 00 00 "    # 0006: MOV EAX,1111h
    "8b 1e 08 00 "          # 000C: BX reads the immediate as guest data
    "a3 00 01 "             # 0010: store AX
    "40 a3 02 01 "          # 0013: increment and store AX
    "a3 04 01 90 eb fe"     # 0017: write to prefilled word, NOP, loop at 001B
).ljust(0x20, b"\0") + bytes.fromhex(
    "30 e4 cd 1a 89 d3 "    # remember BIOS clock ticks in BX
    "30 e4 cd 1a 29 da 83 fa 06 72 f5 eb d3"  # wait six guest ticks for video, jump to 0006h
)


def _observe(session):
    regs = session.registers()
    values = regs.get("general", regs)
    return (int(regs["instruction_pointer"], 16), int(values["eax"], 16),
            int(values["ebx"], 16) & 0xffff, session.memory("1000:0100", length=4)["hex"])


def _exercise(session, layer, overlay, *, write_outcome):
    entry = session.breakpoint("1000:0006")
    assert session.run(timeout_ms=5000)["outcome"] == "breakpoint"
    session.delete_breakpoint(entry["breakpoint_id"])
    start = session.save_state()["artifact"]
    observations = []
    for stack, value in (([], 0x1111), ([layer], 0x2222)):
        session.load_state(start)
        session.layers(stack)
        assert session.memory("1000:0008", length=2)["hex"] == pack("<H", value).hex()
        hook = session.hook("1000:0013", actions=[
            {"op": "registers", "registers": {"eax": {"expected": value, "value": 0x3333}}},
        ])
        hit = session.run(stop_on_hook=True, timeout_ms=5000)
        assert hit["outcome"] == "hook"
        assert [h["hook"] for h in hit["hook_hits"]] == [hook["hook"]]
        assert not session.hooks()["hooks"]
        state = _observe(session)
        assert state == (0x13, 0x3333, value, pack("<HH", value, 0).hex())
        observations.append((hit["outcome"], state))
        bp = session.breakpoint("1000:0017")
        result = session.run(timeout_ms=5000)
        assert result["outcome"] == "breakpoint"
        state = _observe(session)
        assert state == (0x17, 0x3334, value, pack("<HH", value, 0x3334).hex())
        observations.append((result["outcome"], state))
        session.delete_breakpoint(bp["breakpoint_id"])
        session.layers([])
        assert session.memory("1000:0008", length=2)["hex"] == "1111"

    # The CPUs take different paths here. DOSBox fetches the modified MOV,
    # Rust-DOS substitutes its register result and fetches the load natively.
    for stack, data in (([overlay], 0x1111), ([layer, overlay], 0x2222)):
        session.load_state(start)
        session.layers(stack)
        point = session.breakpoint("1000:0010")
        hit = session.run(timeout_ms=5000)
        assert hit["outcome"] == "breakpoint"
        observation = _observe(session)
        assert observation == (0x10, 0x12345678, data, "00000000")
        if write_outcome == "watchpoint":
            assert hit["native_steps"] == 1 and len(hit["substitutions"]) == 1
            assert hit["substitutions"][0]["native_fetch"] is False
        observations.append((hit["outcome"], observation))
        session.delete_breakpoint(point["breakpoint_id"])

    session.load_state(start)
    watched = session.breakpoint("1000:0100", access="w", length=1)
    result = session.run(timeout_ms=5000)
    [watch] = watched["breakpoints"]
    changed = _observe(session)
    assert changed == (0x13, 0x1111, 0x1111, "11110000")
    assert result["outcome"] == write_outcome
    session.delete_breakpoint(watch["breakpoint_id"])

    # A same-value store triggers DOSBox-X's write breakpoint, while
    # Rust-DOS only detects a changed value. Keep a distinct stop after NOP.
    session.breakpoint("1000:0104", access="w", length=1)
    session.breakpoint("1000:001b")
    result = session.run(timeout_ms=5000)
    assert result["outcome"] == "breakpoint"
    assert _observe(session) == (0x1A if write_outcome == "breakpoint" else 0x1B,
                                 0x1112, 0x1111, "11111211")
    assert session.memory("1000:0104", length=2)["hex"] == "1211"

    # Compare the slower instruction-qualified Rust-DOS path against
    # native DOSBox-X data stops at the read and the unchanged write.
    session.load_state(start)
    options = {"view": "instruction"} if write_outcome == "watchpoint" else {}
    read = session.breakpoint("1000:0008", access="r", length=1, **options)
    result = session.run(timeout_ms=5000)
    assert result["outcome"] == "breakpoint"
    fetched = _observe(session)
    assert fetched == (0x10, 0x1111, 0x1111, "00000000")
    if options:
        assert result["stop_reason"]["data_access"]["access"] == "r"
    session.delete_breakpoint(read["breakpoints"][0]["breakpoint_id"])

    same = session.breakpoint("1000:0104", access="w", length=1, **options)
    result = session.run(timeout_ms=5000)
    assert result["outcome"] == "breakpoint"
    unchanged = _observe(session)
    assert unchanged == (0x1A, 0x1112, 0x1111, "11111211")
    assert session.memory("1000:0104", length=2)["hex"] == "1211"
    if options:
        access = result["stop_reason"]["data_access"]
        assert access["access"] == "w" and not access["changed"]
    session.delete_breakpoint(same["breakpoints"][0]["breakpoint_id"])

    session.load_state(start)
    session.rewind_start(max_steps=5)
    assert session.rewind_record(2)["recorded_count"] == 2
    before = _observe(session)
    assert before == (0x10, 0x1111, 0x1111, "00000000")
    session.rewind_record(2)
    after = _observe(session)
    assert after == (0x14, 0x1112, 0x1111, "11110000")
    assert session.rewind(2)["cursor"] == 2
    assert _observe(session) == before
    session.rewind_record()
    branch = _observe(session)
    assert branch == (0x13, 0x1111, 0x1111, "11110000")
    return observations, changed, fetched, unchanged, before, after, branch


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires RUST_DOS_BIN and FDISBULL_DOSBOX")
def test_native_mz_layers_hooks_and_rewind(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "TRIAL.EXE"
    module = CODE.ljust(0x104, b"\0") + pack("<H", 0x1112)
    image = mz_file(module.ljust(512, b"\0"), ss=0, sp=0x1f0)
    binary.write_bytes(image)
    with Project.create(tmp_path / "trial.fdb", binary) as project:
        project.analyze(max_instructions=20)
        layer = project.debug_layer("alternate", kind="ram", patches=[
            {"address": "1000:0008", "expected_hex": "1111", "data_hex": "2222"},
        ])["layer"]
        overlay = project.debug_layer("wide immediate", kind="execute", patches=[
            {"address": "1000:0008", "expected_hex": "11110000", "data_hex": "78563412"},
        ])["layer"]
        with project.debugger(os.environ["FDISBULL_DOSBOX"], game, backend="dosbox") as dosbox:
            expected = _exercise(dosbox, layer, overlay, write_outcome="breakpoint")
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos",
                              deterministic=True) as rust_dos:
            assert _exercise(rust_dos, layer, overlay, write_outcome="watchpoint") == expected
    assert binary.read_bytes() == image
