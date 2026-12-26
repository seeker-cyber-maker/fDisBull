"""Exercise authored ALU overlays with one independent oracle on all DOS profiles."""
from dataclasses import dataclass
import json

import pytest

from rust_dos_script_cases import PROFILES, launch, script
from test_rust_dos_layers import machine


@dataclass(frozen=True)
class Case:
    op: str
    code: bytes
    dest: str
    source: str | int
    ax: int
    bx: int = 0x8001
    cf: int = 1

    def setup(self):
        # MOV AX,8000h / SUB AX,1 gives AF=OF=1. STC or CLC chooses
        # the carry independently. Neither MOV below changes the flags.
        return (bytes.fromhex("b80080 2d0100") + bytes([0xf9 if self.cf else 0xf8, 0xb8])
                + self.ax.to_bytes(2, "little") + b"\xbb" + self.bx.to_bytes(2, "little"))


def cases():
    # Both directions for AL/AH aliases and AX/BX, then both accumulator sizes.
    for name, base in (("adc", 0x10), ("sbb", 0x18), ("and", 0x20),
                       ("or", 0x08), ("xor", 0x30)):
        for delta, modrm, dest, src, ax, bx in (
                (0, 0xe0, "al", "ah", 0x007f, 0x55aa),
                (2, 0xe0, "ah", "al", 0x807f, 0x1234),
                (1, 0xd8, "ax", "bx", 0xffff, 0x0000),
                (3, 0xd8, "bx", "ax", 0x7fff, 0x8000)):
            yield Case(name, bytes([base + delta, modrm]), dest, src, ax, bx)
        yield Case(name, bytes([base + 4, 0xff]), "al", 0xff, 0xaa55)
        yield Case(name, bytes([base + 5, 0xf0, 0x0f]), "ax", 0x0ff0, 0x700f)
    yield Case("test", bytes.fromhex("84e0"), "al", "ah", 0x0ff0)
    yield Case("test", bytes.fromhex("85d8"), "ax", "bx", 0xaabb)
    yield Case("test", bytes.fromhex("a85a"), "al", 0x5a, 0x11ff)
    yield Case("test", bytes.fromhex("a90080"), "ax", 0x8000, 0x7fff)
    # Matched carry-clear controls and cases where AF must clear.
    for name, opcode in (("adc", 0x14), ("sbb", 0x1c)):
        yield Case(name, bytes([opcode, 0xff]), "al", 0xff, 0xaa55, cf=0)
        yield Case(name, bytes([opcode, 0x01]), "al", 1, 0x4404)


def predicted(case):
    operands = dict(ax=case.ax, bx=case.bx, al=case.ax & 255, ah=case.ax >> 8)
    a = operands[case.dest]
    b = operands.get(case.source, case.source)
    modulus = 65536 if case.dest in ("ax", "bx") else 256
    sign = modulus // 2
    flags, mask = 0, 0x8c5  # PF, ZF, SF plus CF and OF (both clear for logic)
    if case.op in ("adc", "sbb"):
        mask |= 0x10
        direction = 1 if case.op == "adc" else -1
        unsigned = a + direction * (b + case.cf)
        signed = (a if a < sign else a - modulus) + direction * (
            (b if b < sign else b - modulus) + case.cf)
        nibble = (a % 16) + direction * ((b % 16) + case.cf)
        flags |= int(not 0 <= unsigned < modulus)
        flags |= 0x10 if not 0 <= nibble < 16 else 0
        flags |= 0x800 if not -sign <= signed < sign else 0
        value = unsigned % modulus
    else:
        value = {"or": a | b, "and": a & b, "xor": a ^ b, "test": a & b}[case.op]
    flags |= 4 if (value & 255).bit_count() % 2 == 0 else 0
    flags |= 0x40 if value == 0 else 0
    flags |= 0x80 if value >= sign else 0
    ax, bx = case.ax, case.bx
    if case.op != "test":
        if case.dest == "ax":
            ax = value
        elif case.dest == "bx":
            bx = value
        elif case.dest == "al":
            ax = (ax & 0xff00) | value
        else:
            ax = (ax & 255) | (value << 8)
    return ax, bx, flags, mask


def check_dispatch(lane, case, result, under):
    if lane == "dosbox":
        return "DOSBox-X execute layer"
    native = lane.startswith("native-")
    transition = "native_fetch" if native else "paused_substitution"
    assert result["completed"] and result["last_transition"] == transition
    assert result["native_steps"] == result["native_fetch_steps"] == int(native)
    row, = result["substitutions"]
    assert row["native_fetch"] is native
    assert row["execution_bytes"] == case.code.hex() and row["ram_bytes"] == under.hex()
    assert row["undefined_eflags_mask"] == (0 if case.op in ("adc", "sbb") else 0x10)
    assert row["guest_ram_bytes_written"] == row["patch_bytes_written"] == 0
    if native:
        fetch = row["fetch"]
        assert fetch["verified"] and fetch["dispatched"] and fetch["substitution"]
        assert bytes.fromhex(fetch["expected"]) == under
        assert bytes.fromhex(fetch["effective"]) == case.code
    else:
        assert "fetch" not in row and row["guest_elapsed_ns"] == 0
    return transition


def observe(d, lane, address, ip, size):
    code = dict(op="code", address=address, length=size)
    ram = dict(op="memory", address=address, length=size)
    regs = dict(op="registers")
    if lane != "dosbox":
        _, before, effective, executed, after, memory = script(d,
            dict(op="step", count=5), regs, code, dict(op="step"), regs, ram)
    else:
        # DOSBox-X refuses scripted step with layers active. Bracket the
        # single instruction using two verified execution-view stops.
        start, arrived, _, before, effective, target, executed, _, after, memory = script(d,
            {"op": "breakpoint", "address": address, "view": "execute", "as": "start"},
            {"op": "run", "expect": "breakpoint", "timeout_ms": 10000},
            {"op": "delete-breakpoint", "breakpoint_id": "$start.breakpoint_id"},
            regs, code,
            {"op": "breakpoint", "address": f"1000:{ip + size:04x}", "view": "execute", "as": "target"},
            {"op": "run", "expect": "breakpoint", "timeout_ms": 10000},
            {"op": "delete-breakpoint", "breakpoint_id": "$target.breakpoint_id"},
            regs, ram)
        for point, stop in ((start, arrived), (target, executed)):
            assert point["bytes_verified"]
            assert stop["session"]["stop_reason"]["breakpoint_id"] == point["breakpoint_id"]
        assert start["runtime_bytes"] == effective["hex"]
    return before, effective, executed, after, memory


@pytest.mark.parametrize("lane", PROFILES)
def test_script_register_alu(tmp_path, lane):
    matrix = list(cases())
    program = b"".join(c.setup() + b"\x90" * len(c.code) for c in matrix) + b"\xeb\xfe" + bytes(16)
    patched = b"".join(c.setup() + c.code for c in matrix) + b"\xeb\xfe" + bytes(16)
    with machine(tmp_path, program.hex()) as project, launch(project, tmp_path / "game", lane) as d:
        if lane.startswith("native-"):
            assert d._native_feature("step_fetch_logic_v1") and d._native_feature("step_fetch_carry_v1")
        script(d, dict(op="layer-patch", address="1000:0100", name="alu", kind="execute",
                       expected_hex=program.hex(), data_hex=patched.hex()))
        ip = 0x100
        rows = []
        for case in matrix:
            ip += len(case.setup())
            address = f"1000:{ip:04x}"
            size = len(case.code)
            under = b"\x90" * size
            before, code, executed, after, memory = observe(d, lane, address, ip, size)
            assert int(before["ip"], 16) == ip and int(after["ip"], 16) == ip + size, case
            assert code["hex"] == case.code.hex() and memory["hex"] == under.hex(), case
            assert int(before["flags"], 16) & 0x811 == 0x810 | case.cf, case
            ax, bx, flags, mask = predicted(case)
            for reg, initial, value in (("eax", case.ax, ax), ("ebx", case.bx, bx)):
                old = int(before["general"][reg], 16)
                assert old & 0xffff == initial, case
                assert int(after["general"][reg], 16) == (old & ~0xffff) | value, case
            actual = int(after["flags"], 16)
            assert actual & mask == flags, (case, hex(actual), hex(flags), hex(mask))
            route = check_dispatch(lane, case, executed, under)
            if lane != "dosbox":
                assert before["native_cpu_mode"] == after["native_cpu_mode"] == lane.split("-")[1]
                if mask == 0x8c5:
                    # An implementation choice, never an inter-emulator oracle.
                    assert bool(actual & 16) == lane.startswith("stock-")
            rows.append(dict(address=address, op=case.op, code=code["hex"], ram=memory["hex"],
                             before_flags=before["flags"], after_flags=after["flags"], mask=mask,
                             eax=after["general"]["eax"], ebx=after["general"]["ebx"], route=route))
            ip += size
        cleared, = script(d, {"op": "layer-stack", "active": []})
        assert not cleared["active"]
        assert d.memory("1000:0100", length=len(program))["hex"] == program.hex()
        (tmp_path / "observations.json").write_text(json.dumps(dict(lane=lane, rows=rows), indent=2))
    assert (tmp_path / "game/LOOP.COM").read_bytes() == program
