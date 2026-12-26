"""Check dword saves and restores on an ordinary 16-bit DOS stack."""
import os

import iced_x86 as ix
import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_access import _instruction_plan
from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from test_rust_dos_access import machine as machine


REGS = ("eax", "ecx", "edx", "ebx", "esp", "ebp", "esi", "edi")
VALUES = (0x10111111, 0x20222222, 0x30333333, 0x40444444, 0xabcd01c0, 0x50555555, 0x60666666, 0x70777777)
FRAME = "77777770 66666660 55555550 c001cdab 44444440 33333330 22222220 11111110".replace(" ", "")


def _loads(values):
    return b"".join(bytes([0x66, 0xb8 + i]) + value.to_bytes(4, "little")
                    for i, value in enumerate(values) if value is not None)


SETUP = _loads(VALUES)
CLEAR = _loads([None if reg == "esp" else 0 for reg in REGS])
# Bytes through next hit, operation, SP, expected memory delta, register changes.
EVENTS = [
    ("6660", "PUSHAD", 0x1a0, (0, FRAME), {}),
    ("66c706ac01efbeadde", "MOV", 0x1a0, (12, "efbeadde"), {}),  # corrupt discarded ESP
    (CLEAR.hex() + "6661", "POPAD", 0x1c0, None, {}),
    ("6650", "PUSH", 0x1bc, (28, "11111110"), {}),  # same-value write
    ("665b", "POP", 0x1c0, None, {"ebx": VALUES[0]}),
    ("666a80", "PUSH", 0x1bc, (28, "80ffffff"), {}),
    ("6659", "POP", 0x1c0, None, {"ecx": 0xffffff80}),
    ("666878563412", "PUSH", 0x1bc, (28, "78563412"), {}),
    ("668fc2", "POP", 0x1c0, None, {"edx": 0x12345678}),
    ("66fff2", "PUSH", 0x1bc, (28, "78563412"), {}),
    ("665f", "POP", 0x1c0, None, {"edi": 0x12345678}),
]


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires paired DOS debuggers")
@pytest.mark.parametrize("real_mode", [False, True])
def test_paired_dword_stack(tmp_path, real_mode):
    game = tmp_path / "guest"
    game.mkdir()
    path = game / "STACK32.COM"
    code = SETUP + b"".join(bytes.fromhex(row[0]) for row in EVENTS) + b"\xeb\xfe"
    assert len(code) <= 0xa0
    path.write_bytes(code.ljust(0xc0, b"\0"))
    with Project.create(tmp_path / "stack32.fdb", path, image="com") as project:
        project.analyze()
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            executable = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(executable, game, backend=backend, deterministic=rust,
                                  real_mode=real_mode and rust) as d:
                point = d.breakpoint("1000:01a0", access="rw", length=32,
                                     view="instruction" if rust else "static")
                if rust:
                    skip = d.breakpoint("1000:01ac", access="r", length=4, view="instruction")
                    saved_bp = d.breakpoint("1000:01ab", access="r", view="instruction")
                    saved_bx = d.breakpoint("1000:01b0", access="r", view="instruction")
                ip = 0x100 + len(SETUP)
                expected = dict(zip(REGS, VALUES, strict=True))
                memory = bytearray(32)
                for encoded, op, sp, write, changes in EVENTS:
                    ip += len(bytes.fromhex(encoded))
                    stop = d.run(timeout_ms=10000)
                    assert stop["outcome"] == "breakpoint"
                    regs = d.registers()
                    assert int(regs["instruction_pointer"], 16) == ip
                    expected.update(changes, esp=0xabcd0000 | sp)
                    assert {k: int(regs["general"][k], 16) for k in REGS} == expected
                    old = bytes(memory)
                    if write:
                        offset, new = write
                        memory[offset:offset + len(new) // 2] = bytes.fromhex(new)
                    assert d.memory("1000:01a0", length=32)["hex"] == memory.hex()
                    if rust:
                        reason = stop["stop_reason"]
                        spans = [(write[0], len(write[1]) // 2)] if write else [(28, 4)]
                        matches = {point["breakpoint_id"]: [0]}
                        if op == "POPAD":
                            spans = [(0, 12), (16, 16)]
                            matches = {point["breakpoint_id"]: [0, 1],
                                       saved_bp["breakpoint_id"]: [0], saved_bx["breakpoint_id"]: [1]}
                        assert skip["breakpoint_id"] not in reason["breakpoint_ids"]
                        assert reason["matched_operand_indices"] == matches
                        for item, (start, size) in zip(reason["data_accesses"], spans, strict=True):
                            assert item["segment"] == ("ds" if op == "MOV" else "ss")
                            assert item["access"] == ("w" if write else "r")
                            assert (item["mnemonic"], item["offset"], item["length"]) == (op, 0x1a0 + start, size)
                            assert item["before_hex"] == old[start:start + size].hex()
                            assert item["after_hex"] == memory[start:start + size].hex()
                            assert item["changed"] == (item["before_hex"] != item["after_hex"])
                            assert item["native_fetch"] and not item["hardware_bus_observed"]


def _plan(code, sp=0x1c0, *, ss=0x1000, attr="0093", session=None):
    data = bytes.fromhex(code)
    regs = dict(zip(REGS, VALUES, strict=True))
    regs.update(eip=0x100, cs=0x1000, ss=ss, esp=0xabcd0000 | sp, eflags=0x202)
    cache = dict(selector=f"{ss:04x}", base=f"{ss * 16:08x}", limit="0000ffff", attr=attr)
    raw = dict(system=dict(mode="real", segments=dict(ss=cache)))
    ins = ix.Decoder(16, data, ip=regs["eip"]).decode()
    return _instruction_plan(session, ins, data, regs, raw)


@pytest.mark.parametrize("code,sp", [
    ("6650", 3), ("6658", 0xfffc), ("6660", 31), ("6661", 0xffe0),
    ("666a80", 1), ("66fff0", 1), ("668fc0", 0xffff),
])
def test_dword_stack_wrap_refused_before_read(code, sp):
    with pytest.raises(UnqualifiedBoundary, match="wrap"):
        _plan(code, sp)


@pytest.mark.parametrize("code", [
    "6654", "665c", "66fff4", "668fc4",  # explicit ESP aliases
    "66ff37", "668f07", "66ff368001", "668f068001",  # memory
    "2e6660", "666661", "f36650", "66675b", "669c", "669d", "66c3",
])
def test_unqualified_dword_stack_form_refused(code):
    with pytest.raises(UnqualifiedBoundary):
        _plan(code)


@pytest.mark.parametrize("code,sp", [("6650", 0x103), ("6660", 0x121)])
def test_dword_stack_self_store_refused(code, sp):
    with pytest.raises(UnqualifiedBoundary, match="own instruction"):
        _plan(code, sp)


def test_dword_stack_requires_ordinary_writable_segment_and_complete_input():
    with pytest.raises(UnqualifiedBoundary, match="16-bit DOS stack"):
        _plan("6658", attr="4093")
    with pytest.raises(UnqualifiedBoundary, match="conventional RAM"):
        _plan("6660", 0x20, ss=0x9fff)

    class Short:
        def memory(self, address, *, length):
            assert address["offset"] == 0x101a0 and length == 32
            return dict(hex=FRAME[:-2])

    with pytest.raises(UnqualifiedBoundary, match="Incomplete"):
        _plan("6661", 0x1a0, session=Short())


@pytest.mark.parametrize("machine", [
    bytes.fromhex("66bc" + value + " " + code + " ebfe").ljust(0xc0, b"\0")
    for value, code in [("1f00cdab", "6660"), ("e0ffcdab", "6661"), ("c001cdab", "665c"),
                        ("c001cdab", "66ff368001"), ("0901cdab", "6650")]
], indirect=True)
def test_dword_rejection_stays_at_prior_boundary(machine):
    machine.step()
    machine.breakpoint("1000:01a0", access="rw", length=32, view="instruction")
    before = machine.status()
    with pytest.raises(UnqualifiedBoundary):
        machine.run(timeout_ms=5000)
    after = machine.status()
    assert after["paused"] and machine.memory("1000:01a0", length=32)["hex"] == "00" * 32
    for field in ("icount", "state_seq", "stop_seq", "cs_ip"):
        assert before[field] == after[field]
