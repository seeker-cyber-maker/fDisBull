"""Compare guest-visible data and registers. A host substitution is not a CPU fetch."""
import os

import pytest

from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from fdisbull.rust_dos_overlay import _substitution
from test_rust_dos_layers import machine, start

native = pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")


@pytest.mark.parametrize("flags", [0, 0x8d5, 1, 4, 64, 128, 2048, 0x880])
def test_all_inverted_conditional_encodings(flags):
    regs = {"eflags": flags, "eip": 0x200}
    for n in range(0, 16, 2):
        for code in (bytes([0x70+n, 2]), bytes([15, 0x80+n, 2, 0])):
            inv = bytearray(code)
            inv[1 if len(code) == 4 else 0] ^= 1
            assert {_substitution(x, regs)["eip"] for x in (code, inv)} == {0x200+len(code), 0x202+len(code)}


@native
def test_execute_stack_restore_and_guest_read(tmp_path):
    with machine(tmp_path, "b81111 8b1e0101 ebfe") as p, start(p, tmp_path) as d:
        base = d.save_state()
        first = d.layer_patch("execution", "1000:0101", expected_hex="1111", data_hex="2222",
                              kind="execute")["layer"]
        ram = d.layer_patch("visible", "1000:0101", expected_hex="1111", data_hex="3333")["layer"]
        second = d.layer_patch("top", "1000:0101", expected_hex="1111", data_hex="4444",
                               kind="execute")["layer"]
        stack = d.save_state()
        for saved, layers, ax, bx in ((base, [first], "2222", "1111"), (stack, None, "4444", "3333"),
                                      (base, [ram, second, first], "2222", "3333")):
            d.load_state(saved["artifact"])
            if layers:
                d.layers(layers)
            else:
                assert d.layers()["active"] == [first, ram, second]
            assert d.code("1000:0100", length=3)["hex"] == "b8"+ax
            assert d.code("1000:0100", length=3, view="ram")["hex"] == "b8"+bx
            with pytest.raises(ValueError, match="substitution"):
                d.resume()
            with pytest.raises(ValueError, match="substitution"):
                d.trace(count=1)
            d.breakpoint("1000:0107")
            r = d.run()
            assert r["outcome"] == "breakpoint"
            assert r["native_steps"] == 1 and len(r["substitutions"]) == 1
            assert not r["substitutions"][0]["native_fetch"]
            assert d.registers()["ax"] == ax and d.registers()["bx"] == bx
            assert d.memory("1000:0101", length=2)["hex"] == bx
        d.layers([])
        assert d.memory("1000:0101", length=2)["hex"] == "1111"


@native
def test_zero_ram_cave_and_hook_ownership(tmp_path):
    with machine(tmp_path, "90 90 90 ebfe" + "00"*48) as p, start(p, tmp_path) as d:
        cave = d.cave("return", address="1000:0110", code_hex="b8efbe", return_to="1000:0103")
        end = d.breakpoint("1000:0103")
        with pytest.raises(ValueError, match="conflicts"):
            d.hook("1000:0103", actions=[dict(op="layers", layers=[])])
        d.hook("1000:0101", actions=[dict(op="layers", layers=[cave["layer"]]),
                                     dict(op="redirect", address="1000:0110")])
        with pytest.raises(ValueError, match="conflicts"):
            d.breakpoint(dict(space="linear", offset=d.runtime_base+1))
        result = d.run()
        assert result["outcome"] == "breakpoint" and len(result["hook_hits"]) == 1
        assert result["stop_reason"]["breakpoint_id"] == end["breakpoint_id"]
        assert d.registers()["ax"] == "BEEF"
        assert d.memory("1000:0110", length=8)["hex"] == "00"*8
        assert len(result["substitutions"]) == 2


@native
@pytest.mark.parametrize("code", ["7504", "0f850400"])
def test_short_and_near_branch_modes(tmp_path, code):
    with machine(tmp_path, "31c0"+code+"90"*12+"ebfe") as p, start(p, tmp_path) as d:
        d.step()  # XOR AX,AX sets ZF, so the original JNZ falls through.
        base = d.save_state()
        for mode in ("invert", "taken", "fallthrough"):
            d.load_state(base["artifact"])
            d.branch(mode, "1000:0102", mode=mode)
            count = len(code)//2 if mode == "fallthrough" else 1
            result = d.step(count)
            assert result["completed"] and not result["native_steps"]
            assert int(d.registers()["ip"], 16) == 0x102 + len(code)//2 + (0 if mode == "fallthrough" else 4)
            assert d.memory("1000:0102", length=len(code)//2)["hex"] == code


@native
def test_guest_modified_underlay_and_unsupported_patch_stop(tmp_path):
    with machine(tmp_path, "c606060144 b81111 ebfe") as p, start(p, tmp_path) as d:
        d.layer_patch("guard", "1000:0106", kind="execute", expected_hex="1111", data_hex="2222")
        assert d.run()["outcome"] == "layer_conflict"
        before = d.status()
        assert d.memory("1000:0106", length=2)["hex"] == "4411"
        d.layers([])
        d.layer_patch("unsupported", "1000:0105", kind="execute", expected_hex="b8", data_hex="a3")
        with pytest.raises(UnqualifiedBoundary, match="substitution"):
            d.step()
        assert d.status()["icount"] == before["icount"]
        assert d.registers()["ip"] == "0105"


@pytest.mark.parametrize("code, eax, flags, expected, status", [
    ("88e0", 0x1234abcd, 1, 0x1234abab, 1),  # MOV AL,AH
    ("00c4", 0x12347f01, 1, 0x12348001, 0x890),  # ADD AH,AL
    ("80ec01", 0x12348001, 1, 0x12347f01, 0x810),  # SUB AH,1
    ("6683c0ff", 1, 0, 0, 0x55),  # ADD EAX,-1
    ("83f8ff", 0x12340000, 0, 0x12340000, 0x11),  # CMP AX,-1
    ("40", 0xabcdffff, 0, 0xabcd0000, 0x54),
    ("fec8", 0xabcd0000, 1, 0xabcd00ff, 0x95),
    ("6648", 0x80000000, 1, 0x7fffffff, 0x815),
    ("84e0", 0x0102, 0x8d5, 0x0102, 0x54),  # TEST AL,AH
    ("31c0", 0xffff1122, 1, 0xffff0000, 0x44),
    ("2480", 0x123400ff, 1, 0x12340080, 0x80),
    ("0c03", 0x12340000, 1, 0x12340003, 4),
])
def test_scalar_substitution(code, eax, flags, expected, status):
    initial = dict(eax=eax, eflags=0x23202 | flags, eip=0x100)
    result = {**initial, **_substitution(bytes.fromhex(code), initial)}
    assert result == dict(eax=expected, eflags=0x23202 | status, eip=0x100 + len(code)//2)


@pytest.mark.parametrize("opcode, cx, zf, after, taken", [
    (0xe0, 0, False, 0xffff, True),
    (0xe0, 2, True, 1, False),
    (0xe1, 2, True, 1, True),
    (0xe1, 2, False, 1, False),
    (0xe2, 1, True, 0, False),
    (0xe3, 0, False, 0, True),
    (0xe3, 1, False, 1, False),
])
def test_loop_substitution(opcode, cx, zf, after, taken):
    initial = dict(ecx=0x12340000 | cx, eflags=0x202 | (zf << 6), eip=0x100)
    result = {**initial, **_substitution(bytes([opcode, 0xfe]), initial)}
    assert result == dict(initial, ecx=0x12340000 | after, eip=0x100 if taken else 0x102)


@pytest.mark.parametrize("code", [
    "", "90 90", "eb", "b801", "8907", "8b07", "800701", "ff07",
    "8cd8", "8ed8", "0f20c0", "f001c0", "f340", "2e40", "666640",
    "67e2fe", "66e900000000", "ffe0", "e80000", "c3", "cd21", "50",
])
def test_unqualified_substitutions(code):
    initial = dict(eax=0, eflags=0x202, eip=0x100)
    with pytest.raises(UnqualifiedBoundary):
        _substitution(bytes.fromhex(code), initial)


def test_substitution_preserves_the_undefined_carry_and_overflow_bits():
    initial = dict(eax=0x80, eflags=0xa13, eip=0x100)
    result = _substitution(bytes.fromhex("c0e008"), initial)  # SHL AL,8
    assert result["eax"] == 0
    assert result["eflags"] & 0x811 == initial["eflags"] & 0x811


@native
@pytest.mark.skipif(not os.environ.get("FDISBULL_DOSBOX"), reason="requires FDISBULL_DOSBOX")
def test_paired_execute_arithmetic_branches_and_native_flags(tmp_path):
    # Loop twice to wrap AX without changing the top half of EAX. Check
    # CX and AX before overflowing AH. The guest reads FLAGS and the RAM
    # hidden beneath the first two substituted bytes using native code.
    patch = bytes.fromhex("66b8feff3412 b90200 40 e2fd e302 cd20 85c0 7402 cd20 b47f fec4")
    ram = "90" * len(patch)
    tail = "9c 5d 8b1e0001"
    stop = 0x100 + len(patch) + len(bytes.fromhex(tail))
    with machine(tmp_path, ram + tail + " ebfe" + "00"*13) as p:
        layer = p.debug_layer("counted loop", kind="execute", patches=[
            dict(address="1000:0100", expected_hex=ram, data_hex=patch.hex())])["layer"]
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            binary = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with p.debugger(binary, tmp_path / "game", backend=backend, deterministic=rust) as d:
                d.layers([layer])
                d.breakpoint(f"1000:{stop:04x}", view="execute")
                hit = d.run(timeout_ms=10000)
                assert hit["outcome"] == "breakpoint"
                regs = d.registers()
                values = regs["general"]
                assert int(regs["instruction_pointer"], 16) == stop
                assert int(values["eax"], 16) == 0x12348000
                assert int(values["ecx"], 16) & 0xffff == 0
                assert int(values["ebp"], 16) & 0x8d5 == 0x890
                assert int(values["ebx"], 16) & 0xffff == 0x9090
                assert d.memory("1000:0100", length=len(patch))["hex"] == ram
                if rust:
                    assert hit["native_steps"] == 3 and len(hit["substitutions"]) == 11
                    for sub in hit["substitutions"]:
                        assert not sub["native_fetch"] and sub["guest_ram_bytes_written"] == 0
                        assert sub["undefined_eflags_mask"] == (0x10 if sub["execution_bytes"] == "85c0" else 0)


@native
def test_reject_memory_and_unmapped_loop_before_any_edit(tmp_path):
    with machine(tmp_path, "b90200 9090 ebfe") as p, start(p, tmp_path) as d:
        d.step()
        original = d.registers()
        before = d.status()
        for patch in ("0107", "8b07", "e27f"):  # ADD [BX],AX, MOV AX,[BX], LOOP outside image
            d.layer_patch(patch, "1000:0103", kind="execute", expected_hex="9090", data_hex=patch)
            with pytest.raises(UnqualifiedBoundary, match="substitution"):
                d.step()
            after = d.registers()
            assert after["general"] == original["general"]
            assert after["eflags"] == original["eflags"] and after["ip"] == "0103"
            assert d.status()["icount"] == before["icount"]
            assert d.memory("1000:0103", length=2)["hex"] == "9090"
            d.layers([])


def test_substitute_adc_sbb_across_carry_control():
    regs = dict(eax=0xabcd7fff, eflags=0x202, eip=0x100)
    for code, value, flags in [
        ("f9", 0x7fff, 0x203), ("150000", 0x8000, 0xa96),
        ("f5", 0x8000, 0xa97), ("1dffff", 0x8000, 0x297), ("f8", 0x8000, 0x296),
    ]:
        regs.update(_substitution(bytes.fromhex(code), regs))
        assert regs["eax"] == 0xabcd0000 | value and regs["eflags"] == flags
    assert regs["eip"] == 0x109
