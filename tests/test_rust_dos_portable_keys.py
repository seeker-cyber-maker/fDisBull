"""Observe BIOS words separately from native keyboard operation receipts."""
import os

import pytest

from fdisbull.project import Project


@pytest.fixture
def keys(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    path = game / "KEYS.COM"
    # ES:DI = PSP:0120. Repeatedly store INT 16h AH=0 ASCII/scan words.
    path.write_bytes(bytes.fromhex("bf2001 30e4 cd16 ab ebf9").ljust(128, b"\0"))
    with Project.create(tmp_path / "keys.fdb", path, image="com") as project:
        project.analyze()
        yield project, game


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires both DOS debuggers")
@pytest.mark.parametrize("backend", ["rust-dos", "dosbox"])
def test_bios_words_and_default_intervals(keys, backend):
    project, game = keys
    rust = backend == "rust-dos"
    exe = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
    with project.debugger(exe, game, backend=backend, deterministic=rust) as d:
        first = d.keyboard_type("abc")
        assert first["accepted"] and first["delivery"] == "queued"
        if rust:
            assert first["held"] and not first["delivered"]
            assert first["pacing"]["nominal_hold_ms"] == first["pacing"]["nominal_gap_ms"] == 40
            # Native /type previously delivered two letters by 50 guest ms.
            d.run(guest_ms=50)
            assert d.memory("1000:0120", length=6)["hex"] == "611e00000000"
            assert not d.input_result(first["op"])["delivered"]
        d.run(guest_ms=400)
        assert d.memory("1000:0120", length=6)["hex"] == "611e6230632e"
        if rust:
            assert d.input_result(first["op"])["delivered"]

        for offset, options in (("0126", dict(hold_ms=40, gap_ms=40)),
                                ("012e", dict(hold_ms=30, gap_ms=20))):
            typed = d.keyboard_type("Az!", **options)
            d.run(guest_ms=450)
            pressed = d.keyboard_press("/", modifiers=["shift"], **options)
            d.run(guest_ms=200)
            assert d.memory("1000:" + offset, length=8)["hex"] == "411e7a2c21023f35"
            if rust:
                assert d.input_result(typed["op"])["delivered"]
                assert d.input_result(pressed["op"])["delivered"]


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires Rust-DOS")
def test_default_text_preserves_queue_and_held_key_ownership(keys):
    project, game = keys
    with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos",
                          deterministic=True) as d:
        first = d.keyboard_press("a")
        second = d.keyboard_type("Ab?")
        assert second["queued"] == first["queued"] + 15
        with pytest.raises(ValueError, match="empty native"):
            d.keyboard_type("x", gap_ms=20)
        d.run(guest_ms=500)
        assert d.memory("1000:0120", length=10)["hex"] == "611e411e62303f350000"
        assert d.input_result(first["op"])["delivered"]
        assert d.input_result(second["op"])["delivered"]

        leases = [d.keyboard_key_down(key)["lease"] for key in ("shift", "ctrl")]
        for lease in reversed(leases):
            with pytest.raises(ValueError, match="leases"):
                d.keyboard_type("A")
            assert d.keyboard_key_up(lease)["consumed"]
        d.run(guest_ms=200)
        assert d.memory("1000:0128", length=2)["hex"] == "0000"
