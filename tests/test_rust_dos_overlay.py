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
