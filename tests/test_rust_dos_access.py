"""Checked Rust-DOS data access tests with original DOS COM instructions."""
import os

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_boundary import UnqualifiedBoundary


PROGRAM = bytes.fromhex(
    "b8 34 12 "             # 0100 MOV AX,1234h
    "a3 40 01 "             # 0103 unchanged [0140] = AX
    "bb 40 01 be 02 00 "    # 0106 BX=0140, SI=2
    "8a 60 fe "             # 010C MOV AH,[BX+SI-2] (low byte into AH)
    "40 "                   # 010F INC AX
    "a3 42 01 "             # 0110 MOV [0142],AX
    "c6 06 40 01 07 "       # 0113 MOV byte [0140],7
    "66 a1 40 01 "          # 0118 MOV EAX,[0140]
    "f2 a4 eb fe"           # 011C unsupported REPNE MOVSB must not execute
).ljust(0x40, b"\0") + bytes.fromhex("34120000")


@pytest.fixture
def machine(tmp_path, request):
    if not os.environ.get("RUST_DOS_BIN"):
        pytest.skip("requires RUST_DOS_BIN")
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "ACCESS.COM"
    binary.write_bytes(getattr(request, "param", PROGRAM))
    with Project.create(tmp_path / "access.fdb", binary, image="com") as project:
        project.analyze(max_instructions=32)
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos",
                              deterministic=True) as session:
            yield session


def _hit(session, bp, ip, mode, old, new):
    result = session.run(timeout_ms=5000)
    assert result["outcome"] == "breakpoint"
    assert result["breakpoint_id"] == bp["breakpoint_id"]
    assert result["status"]["stop"]["reason"] == "step"
    assert int(session.registers()["ip"], 16) == ip
    access = result["stop_reason"]["data_access"]
    stop = result["stop"]
    assert stop["format"] == "fdisbull-debug-stop-1" and stop["native_kind"] == "step"
    assert stop["context"] == "dos-cpu" and stop["trigger"] == "watchpoint"
    assert stop["registers_stage"] == "after-access" and stop["instruction_completed"] is None
    assert stop["causing_instruction"] == access["instruction"] and stop["native_fetch"]
    assert int(stop["resume_pc"]["offset"], 16) == ip
    assert result["native_stop"] == result["status"]["stop"]
    assert access["access"] == mode and not access["hardware_bus_observed"]
    assert access["before_hex"] == old and access["after_hex"] == new
    assert access["changed"] == (old != new)
    return result["stop_reason"]


def test_native_unchanged_store_indexed_read_and_write(machine):
    s = machine
    watched = s.breakpoint("1000:0141", access="w", view="instruction")
    read = s.breakpoint("1000:0140", access="r", length=2)
    both = s.breakpoint("1000:0140", access="rw", length=4, view="instruction")
    hit = _hit(s, watched, 0x106, "w", "3412", "3412")
    assert hit["breakpoint_ids"] == [watched["breakpoint_id"], both["breakpoint_id"]]
    assert hit["data_access"]["project_instruction"] == "0x10103"
    s.delete_breakpoint(watched)
    _hit(s, read, 0x10F, "r", "34", "34")
    assert s.registers()["ax"] == "3434"
    s.delete_breakpoint(read)
    _hit(s, both, 0x113, "w", "0000", "3534")
    _hit(s, both, 0x118, "w", "34", "07")
    _hit(s, both, 0x11C, "r", "07123534", "07123534")
    assert s.registers()["eax"].lower() == "34351207"
    with pytest.raises(UnqualifiedBoundary):
        s.run()
    assert s.registers()["ip"].lower() == "011c"
    s.delete_breakpoint(both)
    with pytest.raises(ValueError):
        s.delete_breakpoint(both)


def test_isolated_controls_and_restore(machine):
    s = machine
    start = s.save_state()
    native = s.watchpoint("1000:0140")
    with pytest.raises(ValueError):
        s.breakpoint("1000:0140", access="r")
    s.delete_watchpoint(native["watchpoint_id"])
    point = s.breakpoint("1000:0140", access="rw")
    with pytest.raises(ValueError):
        s.watchpoint("1000:0140")
    with pytest.raises(ValueError):
        s.breakpoint("1000:0103")
    s.load_state(start["artifact"])
    with pytest.raises(ValueError):
        s.delete_breakpoint(point)


@pytest.mark.parametrize("machine", [
    bytes.fromhex(code + " eb fe") for code in (
        "f2 a4", "0f 44 06 00 01", "f7 16 00 01", "f0 ff 06 00 01", "f3 fe 0e 00 01", "64 a1 00 01", "a1 ff ff", "cd 21",
    )
], indirect=True)
def test_refuses_unqualified_instruction_before_dispatch(machine):
    machine.breakpoint("1000:0100", access="rw")
    before = machine.status()
    with pytest.raises(UnqualifiedBoundary):
        machine.run(timeout_ms=2000)
    after = machine.status()
    assert after["paused"]
    for field in ("icount", "state_seq", "stop_seq", "cs_ip"):
        assert after[field] == before[field]


def _verify_scalar(ins, before, after, old, new):
    from fdisbull.rust_dos_access import _check_result
    from fdisbull.rust_dos_scalar import scalar_result

    expected, data, undefined = scalar_result(ins, before, old)
    operand = dict(mnemonic=str(ins), after_hex=data.hex())
    _check_result(expected, after, undefined, [(operand, new)])
    return undefined


def test_failed_mov_readback_rejected():
    import iced_x86 as ix

    mov = ix.Decoder(16, bytes.fromhex("8a 60 ff")).decode()
    with pytest.raises(UnqualifiedBoundary, match="register or flags"):
        _verify_scalar(mov, {"eax": 0xAA001200},
                       {"eax": 0x00003400, "eip": 3}, b"\x34", b"\x34")
    mov = ix.Decoder(16, bytes.fromhex("a3 40 01")).decode()
    with pytest.raises(UnqualifiedBoundary, match="memory readback"):
        _verify_scalar(mov, {"eax": 0x1234},
                       {"eax": 0x1234, "eip": 3}, b"\x34\x12", b"\x34\x10")


def test_instruction_budget_is_not_a_hit(machine, monkeypatch):
    from fdisbull import rust_dos_access

    monkeypatch.setattr(rust_dos_access, "_MAX_STEPS", 1)
    point = machine.breakpoint("1000:0140", access="w", view="instruction")
    result = machine.run(timeout_ms=5000)
    assert result["outcome"] == "instruction_budget" and result["steps"] == 1
    assert result["stop_reason"] is None and machine.registers()["ip"] == "0103"
    _hit(machine, point, 0x106, "w", "3412", "3412")


RMW = bytes.fromhex(
    "31 c0 2d 01 00 "                # AX = -1, carry set
    "fe 06 40 01 fe 0e 40 01 "       # INC/DEC byte 7Fh
    "ff 06 41 01 ff 0e 41 01 "       # INC/DEC word FFFFh
    "31 c0 "                         # XOR AX,AX clears carry
    "66 ff 0e 43 01 66 ff 06 43 01 " # DEC/INC dword 80000000h
    "eb fe"
).ljust(0x40, b"\0") + bytes.fromhex("7f ffff 00000080")


@pytest.mark.parametrize("machine", [RMW], indirect=True)
def test_memory_inc_dec_hits_both_read_and_write_with_flags(machine):
    points = [machine.breakpoint("1000:0140", access=mode, length=7, view="instruction")
              for mode in ("r", "w", "rw")]
    for mnemonic, ip, old, new, flags in [
        ("INC", 0x109, "7f", "80", 0x891),
        ("DEC", 0x10D, "80", "7f", 0x811),
        ("INC", 0x111, "ffff", "0000", 0x055),
        ("DEC", 0x115, "0000", "ffff", 0x095),
        ("DEC", 0x11C, "00000080", "ffffff7f", 0x814),
        ("INC", 0x121, "ffffff7f", "00000080", 0x894),
    ]:
        hit = _hit(machine, points[0], ip, "rw", old, new)
        assert hit["breakpoint_ids"] == [point["breakpoint_id"] for point in points]
        data = hit["data_access"]
        assert data["mnemonic"] == mnemonic
        assert data["eflags_after"] & 0x8D5 == flags
        assert data["carry_preserved"] and data["eflags_before"] & 1 == flags & 1


def test_inc_rejects_wrong_result_flags_and_register_drift():
    import iced_x86 as ix

    ins = ix.Decoder(16, bytes.fromhex("fe 06 40 01")).decode()
    before = dict(eip=0, eflags=3, eax=0)
    after = dict(eip=4, eflags=0x893, eax=0)
    _verify_scalar(ins, before, after, b"\x7f", b"\x80")
    with pytest.raises(UnqualifiedBoundary, match="memory readback"):
        _verify_scalar(ins, before, after, b"\x7f", b"\x7f")
    for changed in (dict(eflags=0x892), dict(eflags=0x93), dict(eax=1), dict(eip=5)):
        with pytest.raises(UnqualifiedBoundary, match="register or flags"):
            _verify_scalar(ins, before, {**after, **changed}, b"\x7f", b"\x80")


ALU = bytes.fromhex(
    "bb 40 01 b8 00 80 "     # BX = 0140, AX = 8000
    "83 3f ff 83 07 ff "     # CMP word [BX],-1 then ADD word [BX],-1
    "66 83 2f ff "           # SUB dword [BX],-1
    "0a 27 38 27 3a 27 "     # OR AH,[BX] then CMP in both directions
    "20 27 f6 07 80 30 27 "  # AND [BX],AH then TEST [BX],80h then XOR [BX],AH
    "02 27 2a 27 80 0f 7f "  # ADD then SUB AH,[BX] then OR [BX],7Fh
    "eb fe"
).ljust(0x40, b"\0") + bytes.fromhex("01000000")


@pytest.mark.parametrize("machine", [ALU], indirect=True)
def test_memory_alu_masked_immediates_and_register_destinations(machine):
    read, write = [machine.breakpoint("1000:0140", access=mode, view="instruction")
                   for mode in ("r", "w")]
    for op, ip, mode, old, new, flags in [
        ("CMP", 0x109, "r", "0100", "0100", 0x011),
        ("ADD", 0x10C, "rw", "0100", "0000", 0x055),
        ("SUB", 0x110, "rw", "00000000", "01000000", 0x011),
        ("OR", 0x112, "r", "01", "01", 0x084),
        ("CMP", 0x114, "r", "01", "01", 0x881),
        ("CMP", 0x116, "r", "01", "01", 0x080),
        ("AND", 0x118, "rw", "01", "01", 0x000),
        ("TEST", 0x11B, "r", "01", "01", 0x044),
        ("XOR", 0x11D, "rw", "01", "80", 0x080),
        ("ADD", 0x11F, "r", "80", "80", 0x801),
        ("SUB", 0x121, "r", "80", "80", 0x885),
        ("OR", 0x124, "rw", "80", "ff", 0x084),
    ]:
        hit = _hit(machine, read, ip, mode, old, new)
        expected = [read] if mode == "r" else [read, write]
        assert hit["breakpoint_ids"] == [p["breakpoint_id"] for p in expected]
        data = hit["data_access"]
        assert data["mnemonic"] == op
        ignored = 0x10 if op in ("AND", "OR", "XOR", "TEST") else 0
        assert data["undefined_eflags_mask"] == ignored
        assert data["eflags_after"] & (0x8D5 & ~ignored) == flags
    assert machine.registers()["ax"] == "8100"


def test_test_operand_ignores_only_undefined_auxiliary_flag():
    import iced_x86 as ix

    ins = ix.Decoder(16, bytes.fromhex("f6 07 80")).decode()
    before = dict(eip=0, eflags=0x803)
    for af in (0, 0x10):
        after = dict(eip=3, eflags=0x46 | af)
        assert _verify_scalar(ins, before, after, b"\x01", b"\x01") == 0x10
        for bit in (1, 4, 0x40, 0x80, 0x200, 0x800):
            with pytest.raises(UnqualifiedBoundary, match="flags readback"):
                _verify_scalar(ins, before, dict(after, eflags=after["eflags"] ^ bit), b"\x01", b"\x01")


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires paired DOS debuggers")
def test_checked_execution_and_data_share_one_resume_boundary(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "SITES.COM"
    binary.write_bytes(bytes.fromhex("b81111 a34001 40 a34201 40 90 ebfe").ljust(68, b"\0"))
    with Project.create(tmp_path / "sites.fdb", binary, image="com") as project:
        project.analyze()
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            view = "instruction" if rust else "static"
            exe = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(exe, game, backend=backend, deterministic=rust) as d:
                sites = {ip: d.breakpoint(f"1000:{ip:04x}", view=view)["breakpoint_id"]
                         for ip in (0x100, 0x103, 0x106, 0x10b, 0x10c)}
                watched = d.breakpoint("1000:0140", access="w", length=4, view=view)
                # Skip the starting PC, coalesce the store and PC at 106h,
                # then rediscover the same breakpoint after a self-jump.
                for ip in (0x103, 0x106, 0x10a, 0x10b, 0x10c, 0x10c):
                    result = d.run(timeout_ms=5000)
                    assert result["outcome"] == "breakpoint"
                    assert int(d.registers()["instruction_pointer"], 16) == ip
                    if rust:
                        stop = result["stop_reason"]
                        ids = [sites[ip]] if ip in sites else []
                        if ids:
                            assert stop["execution_breakpoint_ids"] == ids
                            observation = stop["execution_boundary"]["observation"]
                            assert observation["instruction_completed"] is False
                        if ip in (0x106, 0x10a):
                            ids.append(watched["breakpoint_id"])
                            assert stop["data_access"]["changed"]
                        assert stop["breakpoint_ids"] == ids
                assert d.memory("1000:0140", length=4)["hex"] == "11111211"


def test_checked_execution_requires_analyzed_site_and_unchanged_code(machine):
    d = machine
    for address, length in (("1000:0103", 2), ({"space": "linear", "offset": 0x10103}, 1)):
        with pytest.raises(ValueError, match="one analyzed"):
            d.breakpoint(address, length=length, view="instruction")
    point = d.breakpoint("1000:0103", view="instruction")
    assert point["bytes_verified"]
    d.write_memory("1000:0103", "90", expected_hex="a3")
    with pytest.raises(UnqualifiedBoundary, match="modified"):
        d.run(timeout_ms=5000)
    assert d.registers()["ip"] == "0103"


@pytest.mark.parametrize("op", ["ADC", "SBB"])
def test_all_byte_carry_inputs_against_signed_and_unsigned_arithmetic(op):
    from fdisbull.rust_dos_access import _alu_result

    sign = 1 if op == "ADC" else -1
    for a in range(256):
        for b in range(256):
            for carry in (0, 1):
                value, flags, undefined = _alu_result(op, a, b, 128, 0x202 | carry, 0)
                full = a + sign * (b + carry)
                signed = (a - 256 if a >= 128 else a) + sign * ((b - 256 if b >= 128 else b) + carry)
                low = a % 16 + sign * (b % 16 + carry)
                assert not undefined and value == full % 256
                assert bool(flags & 1) == (not 0 <= full <= 255)
                assert bool(flags & 0x800) == (not -128 <= signed <= 127)
                assert bool(flags & 0x10) == (not 0 <= low <= 15)
                assert flags & ~0x8d5 == 0x202


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires paired DOS debuggers")
def test_paired_carry_and_borrow_data_stops(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "CARRY.COM"
    # FF + 0 + 1 wraps, then the carry propagates into the next byte.
    # Flip CF to borrow from the word, then consume it in a register.
    binary.write_bytes(bytes.fromhex(
        "b80000 f9 8016400100 8016410100 f5 831e420100 1b064401 f8 11064601 ebfe"
    ).ljust(64, b"\0") + bytes.fromhex("ff7f0000ffff0100"))
    with Project.create(tmp_path / "carry.fdb", binary, image="com") as project:
        project.analyze()
        results = {}
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            exe = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(exe, game, backend=backend, deterministic=rust) as d:
                d.breakpoint("1000:0140", access="rw", length=8)
                rows = []
                for mnemonic in ("ADC", "ADC", "SBB", "SBB", "ADC"):
                    hit = d.run(timeout_ms=5000)
                    assert hit["outcome"] == "breakpoint"
                    if rust:
                        assert hit["stop_reason"]["data_access"]["mnemonic"] == mnemonic
                    regs = d.registers()
                    rows.append((int(regs["instruction_pointer"], 16), int(regs["general"]["eax"], 16) & 0xffff,
                                 d.memory("1000:0140", length=8)["hex"]))
                results[backend] = rows
        assert results["rust-dos"] == results["dosbox"]
        assert results["rust-dos"][-1][1:] == (0, "0080ffffffff0100")
