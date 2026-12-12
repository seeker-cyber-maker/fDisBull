"""Paired layered data breakpoints when only one byte of a word is watched."""

import os

import pytest

from test_rust_dos_layers import machine


pytestmark = pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                                reason="requires paired DOS debuggers")


@pytest.mark.parametrize("real_mode", [False, True])
def test_layered_word_stores_stop_even_when_watched_byte_is_unchanged(tmp_path, real_mode):
    # MOV AX,CAFEh. Redirect both stores from 0142 to 0140, around a native
    # INC word [0140]. The watched high byte never changes, even at INC.
    code = bytes.fromhex("b8feca a34201 ff064001 a34201 8b1e4001 ebfe").ljust(64, b"\0") + bytes.fromhex("feca0000")
    with machine(tmp_path, code.hex()) as project:
        layer = project.debug_layer("redirect stores", kind="execute", patches=[
            dict(address=address, expected_hex="a34201", data_hex="a34001")
            for address in ("1000:0103", "1000:010a")])["layer"]
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            exe = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(exe, tmp_path / "game", backend=backend, deterministic=rust,
                                  real_mode=rust and real_mode) as d:
                d.layers([layer])
                view = "layered" if rust else "execute"
                point = d.breakpoint("1000:0141", access="rw", view=view)
                for ip, expected, access, native, changed, effective in (
                        (0x106, "feca", "w", False, False, "a34001"),
                        (0x10a, "ffca", "rw", True, True, "ff064001"),
                        (0x10d, "feca", "w", False, True, "a34001"),
                        (0x111, "feca", "r", True, False, "8b1e4001")):
                    hit = d.run(timeout_ms=5000)
                    assert hit["outcome"] == "breakpoint", hit
                    assert int(d.registers()["instruction_pointer"], 16) == ip
                    assert d.memory("1000:0140", length=4)["hex"] == expected + "0000"
                    if rust:
                        why = hit["stop_reason"]
                        assert why["breakpoint_ids"] == [point["breakpoint_id"]]
                        op = why["data_access"]
                        assert (op["offset"], op["length"], op["access"]) == (0x140, 2, access)
                        assert op["after_hex"] == expected and op["changed"] is changed
                        assert op["execution_bytes"] == effective
                        assert op["native_fetch"] is hit["stop"]["native_fetch"] is native
                        assert op["hardware_bus_observed"] is False
                        if not native:
                            assert hit["stop"]["source"] == "paused_substitution"
                            assert hit["stop"]["native_kind"] is None
                assert int(d.registers()["general"]["ebx"], 16) & 0xffff == 0xcafe
                assert d.memory("1000:0100", length=17)["hex"] == code[:17].hex()
