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


@pytest.mark.parametrize("profile", ["dosbox", "real", "v86", "native-real", "native-v86"])
def test_shift_hold_ignores_gap_for_a_single_press(tmp_path, profile):
    rust = profile != "dosbox"
    native = profile.startswith("native-")
    variable = "FDISBULL_DOSBOX" if not rust else (
        "FDISBULL_NATIVE_RUST_DOS_BIN" if native else "RUST_DOS_BIN")
    if not os.environ.get(variable):
        pytest.skip(f"requires {variable}")
    game = tmp_path / "game"
    game.mkdir()
    path = game / "SHIFT.COM"
    # Repeatedly read BIOS Shift flags (INT 16h, AH=02). Keep the
    # current flags at 0120 and all flags the program saw at 0121.
    path.write_bytes(bytes.fromhex("b402 cd16 a22001 08062101 ebf3").ljust(34, b"\0"))
    options = dict(backend="rust-dos", real_mode=profile.endswith("real"),
                   deterministic=True, native_extensions=native) if rust else dict(backend="dosbox")
    with Project.create(tmp_path / "shift.fdb", path, image="com") as project:
        project.analyze()
        for params in ({}, {"gap_ms": 41}):
            with project.debugger(os.environ[variable], game, **options) as d:
                def flags():
                    pair = bytes.fromhex(d.memory("1000:0120", length=2)["hex"])
                    return tuple(bool(v & 3) for v in pair)

                start = d.run(guest_ms=25)
                if rust:
                    offset = start["guest_stop_ns"] // 1_000_000 % 10
                    if offset:
                        d.run(guest_ms=10 - offset)
                assert flags() == (False, False)
                press = d.keyboard_press("shift", **params)
                if rust:
                    # The next tick makes Shift. Allow five more ms for
                    # the guest to see each scan code after its tick.
                    d.run(guest_ms=15)
                    assert flags() == (True, True)
                    d.run(guest_ms=30)
                    assert flags() == (True, True)
                    d.run(guest_ms=10)
                    assert flags() == (False, True)
                    d.run(guest_ms=45)
                    assert d.input_result(press["op"])["delivered"]
                else:
                    # DOSBox-X polls stops coarsely. Check the queued
                    # 2 ms start and 40 ms hold, then the guest's flags.
                    queue = d.keyboard_state()["keyboard"]
                    assert queue["pending_events"] == 2 and queue["queued_guest_ms"] == 42
                    d.run(guest_ms=120)
                    assert not d.keyboard_state()["keyboard"]["pending_events"]
                assert flags() == (False, True)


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
