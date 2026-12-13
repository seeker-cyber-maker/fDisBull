"""Compare indirect near transfers and word stack operands on an authored COM."""
import os

import pytest

from fdisbull.project import Project


PROGRAM = (
    bytes.fromhex(
        "bc7a01 bb6e01 be0200 b83001 ba3a01 "  # SP, BX, SI, AX, DX
        "ff30 8f4002 "                         # PUSH [BX+SI], POP [BX+SI+2]
        "ff367001 8f067201 "                   # repeat with direct, same-value stores
        "ff167401 ffd0 ff6006 ebfe"            # CALL [174h], CALL AX, JMP [BX+SI+6]
    ).ljust(0x2c, b"\0")
    + bytes.fromhex("c3 909090 c3 90 ffe2 ebfe")  # RET at 12c/130, JMP DX at 132
).ljust(0x3a, b"\0") + bytes.fromhex("52 ebfe")  # PUSH DX marks register jump landing
DATA = bytes.fromhex("efbe 0000 2c01 3201 0000")  # source, destination, targets, stack

# Post-IP, post-SP, ordered operands, optional written word.
EVENTS = [
    ("PUSH", 0x111, 0x178, [("r", "ds", 0x170), ("w", "ss", 0x178)], "efbe"),
    ("POP",  0x114, 0x17a, [("r", "ss", 0x178), ("w", "ds", 0x172)], "efbe"),
    ("PUSH", 0x118, 0x178, [("r", "ds", 0x170), ("w", "ss", 0x178)], "efbe"),
    ("POP",  0x11c, 0x17a, [("r", "ss", 0x178), ("w", "ds", 0x172)], "efbe"),
    ("CALL", 0x12c, 0x178, [("r", "ds", 0x174), ("w", "ss", 0x178)], "2001"),
    ("RET",  0x120, 0x17a, [("r", "ss", 0x178)], None),
    ("CALL", 0x130, 0x178, [("w", "ss", 0x178)], "2201"),
    ("RET",  0x122, 0x17a, [("r", "ss", 0x178)], None),
    ("JMP",  0x132, 0x17a, [("r", "ds", 0x176)], None),
    ("PUSH", 0x13b, 0x178, [("w", "ss", 0x178)], "3a01"),
]


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires paired DOS debuggers")
@pytest.mark.parametrize("real_mode", [False, True])
def test_paired_near_word_accesses(tmp_path, real_mode):
    game = tmp_path / "guest"
    game.mkdir()
    path = game / "NEAR.COM"
    path.write_bytes(PROGRAM.ljust(0x70, b"\0") + DATA)
    with Project.create(tmp_path / "near.fdb", path, image="com") as project:
        project.analyze()
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            executable = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(executable, game, backend=backend, deterministic=rust,
                                  real_mode=real_mode and rust) as d:
                point = d.breakpoint("1000:0170", length=len(DATA), access="rw",
                                     view="instruction" if rust else "static")
                memory = bytearray(DATA)
                for mnemonic, ip, sp, operands, written in EVENTS:
                    stop = d.run(timeout_ms=10000)
                    assert stop["outcome"] == "breakpoint"
                    regs = d.registers()
                    assert int(regs["instruction_pointer"], 16) == ip
                    assert tuple(int(regs["general"][key], 16) & 0xffff
                                 for key in ("esp", "ebx", "esi", "eax", "edx")) == (
                                     sp, 0x16e, 2, 0x130, 0x13a)
                    expected = []
                    for access, segment, offset in operands:
                        index = offset - 0x170
                        old = memory[index:index + 2].hex()
                        if access == "w":
                            memory[index:index + 2] = bytes.fromhex(written)
                        expected.append((mnemonic, access, segment, offset, 2, old,
                                         memory[index:index + 2].hex()))
                    assert d.memory("1000:0170", length=len(DATA))["hex"] == memory.hex()
                    if rust:
                        reason = stop["stop_reason"]
                        assert reason["matched_operand_indices"] == {
                            point["breakpoint_id"]: list(range(len(operands)))}
                        assert [(op["mnemonic"], op["access"], op["segment"], op["offset"],
                                 op["length"], op["before_hex"], op["after_hex"])
                                for op in reason["data_accesses"]] == expected
