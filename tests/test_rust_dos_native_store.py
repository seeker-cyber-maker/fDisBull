"""Isolated layered execution stops and interpreter stores versus DOSBox-X."""
import os
import struct

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from fdisbull.rust_dos_native_fetch import can_replace, guarded_step
from fdisbull.rust_dos_probe import RustDOSProbeError
from test_rust_dos_layers import machine
from test_rust_dos_native_fetch import _fixture


DOSBOX = os.environ.get("FDISBULL_DOSBOX")
NATIVE = os.environ.get("FDISBULL_NATIVE_RUST_DOS_BIN")
STOCK = os.environ.get("RUST_DOS_BIN")
PAIRED = pytest.mark.skipif(not DOSBOX, reason="requires FDISBULL_DOSBOX")


def _binary(native):
    exe = NATIVE if native else STOCK
    if not exe:
        pytest.skip("requires FDISBULL_NATIVE_RUST_DOS_BIN" if native else "requires RUST_DOS_BIN")
    return exe


def _guard_fixture():
    session, before, status, reply, calls = _fixture()
    before["execution_bytes"] = "a34001"
    before["registers"]["eax"] = 0x34b8
    assert not can_replace(session, before, status)
    session._native_feature = lambda name: name in ("step_fetch_accumulator_v1", "step_fetch_store_v1")
    assert can_replace(session, before, status)
    operand = dict(access="w", linear=0x10140, segment="ds", length=2, before_hex="1111", after_hex="b834")
    data = dict(linear=0x10140, physical=0x10140, access="w", width=2, changed=True, value=0x34b8,
                before="11 11", after="B8 34")
    reply["fetch"].update(effective="A3 40 01", data=data)
    return session, before, status, reply, calls, operand


def test_replacement_store_requires_matching_plan_and_observation():
    session, before, status, reply, calls, op = _guard_fixture()
    for bad in ([], [dict(op, after_hex="ffff")], [dict(op, linear=0x10141)], [dict(op, segment="ss")]):
        with pytest.raises(UnqualifiedBoundary):
            guarded_step(session, before, status, timeout=2, operands=bad)
    assert not calls and not session.closed
    _, _, fetch = guarded_step(session, before, status, timeout=2, operands=[op])
    action, body, kwargs = calls[0]
    assert action == "step_fetch" and kwargs["if_state_seq"] == before["state_seq"]
    assert body["store"] == dict(linear=0x10140, before=[0x11, 0x11], after=[0xb8, 0x34])
    assert fetch == reply["fetch"] and fetch["substitution"]


def test_missing_replacement_write_evidence_closes_without_retry():
    session, before, status, reply, calls, op = _guard_fixture()
    reply["fetch"]["data"] = None
    with pytest.raises(RustDOSProbeError):
        guarded_step(session, before, status, timeout=2, operands=[op])
    assert session.closed and len(calls) == 1


@PAIRED
@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize("real_mode", [True, False])
def test_layered_execution_point_retains_isolated_fetches(tmp_path, real_mode, native):
    exe = _binary(native)
    # Same arithmetic and guest-side FLAGS check as the execute-breakpoint fixture.
    patch = bytes.fromhex("66b8feff3412 b90200 40 e2fd e302 cd20 85c0 7402 cd20 b47f fec4")
    base = bytes([0x90]) * len(patch)
    tail = bytes.fromhex("9c 5d 8b1e0001")
    target = 0x100 + len(patch) + len(tail)
    image = base + tail + bytes.fromhex("ebfe") + bytes(13)
    with machine(tmp_path, image.hex()) as p:
        layer = p.debug_layer("loop", kind="execute", patches=[
            dict(address="1000:0100", expected_hex=base.hex(), data_hex=patch.hex())])["layer"]
        for rust in (False, True):
            options = dict(backend="rust-dos", deterministic=True, real_mode=real_mode,
                           native_extensions=native) if rust else dict(backend="dosbox")
            with p.debugger(exe if rust else DOSBOX, tmp_path / "game", **options) as d:
                d.layers([layer])
                point = d.breakpoint(f"1000:{target:04x}", view="layered" if rust else "execute")
                hit = d.run(timeout_ms=15000)
                assert hit["outcome"] == "breakpoint"
                regs = d.registers()
                assert int(regs["instruction_pointer"], 16) == target
                eax, ebx, ecx, ebp = [int(regs["general"][r], 16) for r in ("eax", "ebx", "ecx", "ebp")]
                assert (eax, ebx & 0xffff, ecx & 0xffff, ebp & 0x8d5) == (0x12348000, 0x9090, 0, 0x890)
                assert d.memory("1000:0100", length=len(image))["hex"] == image.hex()
                if rust:
                    assert hit["stop_reason"]["execution_breakpoint_ids"] == [point["breakpoint_id"]]
                    # LOOP takes INC AX twice. TEST AX,AX is a register
                    # logic fetch. INC AH still uses paused substitution.
                    expected = ["66b8feff3412", "b90200", "40", "e2fd", "40", "e2fd",
                                "e302", "85c0", "7402", "b47f", "fec4"]
                    rows = hit["substitutions"]
                    assert [r["execution_bytes"] for r in rows] == expected
                    assert hit["native_fetch_steps"] == (10 if native else 0)
                    assert hit["native_steps"] == 3 + hit["native_fetch_steps"]
                    for row, code in zip(rows, expected, strict=True):
                        original = b"\x90" * len(bytes.fromhex(code))
                        assert row["ram_bytes"] == original.hex()
                        assert row["undefined_eflags_mask"] == (0x10 if code == "85c0" else 0)
                        assert row["native_fetch"] is (native and code != "fec4")
                        if row["native_fetch"]:
                            fetch = row["fetch"]
                            assert fetch["verified"] and fetch["dispatched"] and fetch["substitution"]
                            assert bytes.fromhex(fetch["expected"]) == original
                            assert bytes.fromhex(fetch["effective"]) == bytes.fromhex(code)
                        else:
                            assert "fetch" not in row
    assert (tmp_path / "game/LOOP.COM").read_bytes() == image


@PAIRED
@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize("real_mode", [True, False])
def test_redirected_stores_match_dosbox_even_when_unchanged(tmp_path, native, real_mode):
    exe = _binary(native)
    base = bytes.fromhex("a34801 a34801 a24a01 a24a01")
    patch = bytes.fromhex("a34001 a34201 a24401 a24501")
    image = (bytes.fromhex("b83412") + base + bytes.fromhex("ebfe")).ljust(64, bytes(1))
    image += bytes.fromhex("3412 0000 34 00 0000 aabbcc")
    with machine(tmp_path, image.hex()) as p:
        layer = p.debug_layer("redirect", kind="execute", patches=[
            dict(address="1000:0103", expected_hex=base.hex(), data_hex=patch.hex())])["layer"]
        for rust in (False, True):
            options = dict(backend="rust-dos", deterministic=True, real_mode=real_mode,
                           native_extensions=native) if rust else dict(backend="dosbox")
            with p.debugger(exe if rust else DOSBOX, tmp_path / "game", **options) as d:
                d.layers([layer])
                d.breakpoint("1000:0140", length=6, access="rw", view="layered" if rust else "execute")
                for index, (width, old, expected) in enumerate([
                    (2, "3412", "341200003400"), (2, "0000", "341234123400"),
                    (1, "34", "341234123400"), (1, "00", "341234123434"),
                ]):
                    hit = d.run(timeout_ms=10000)
                    assert hit["outcome"] == "breakpoint"
                    assert int(d.registers()["instruction_pointer"], 16) == 0x106 + 3 * index
                    assert d.memory("1000:0140", length=11)["hex"] == expected + "0000aabbcc"
                    assert d.memory("1000:0103", length=len(base))["hex"] == base.hex()
                    if rust:
                        row, = hit["substitutions"]
                        access = hit["stop_reason"]["data_access"]
                        assert access["native_fetch"] is row["native_fetch"] is native
                        assert access["hardware_bus_observed"] is False
                        assert access["before_hex"] == old and access["after_hex"] == "3412"[:2 * width]
                        assert access["changed"] is bool(index & 1)
                        assert row["patch_bytes_written"] == 0
                        assert row["guest_ram_bytes_written"] == (width if native or index & 1 else 0)
                        if native:
                            fetch = row["fetch"]
                            assert hit["last_transition"] == "native_fetch"
                            assert fetch == hit["status"]["stop"]["fetch"]
                            assert fetch["verified"] and fetch["substitution"]
                            assert access["native_data_op"] == fetch["op"]
                            assert access["native_data_access"] == fetch["data"]
                            assert fetch["data"]["width"] == width and fetch["data"]["access"] == "w"
                        else:
                            assert "native_data_access" not in access
    assert (tmp_path / "game/LOOP.COM").read_bytes() == image


@pytest.mark.parametrize("native", [False, True])
def test_store_does_not_overwrite_own_bytes_or_other_layers(tmp_path, native, monkeypatch):
    image = bytes.fromhex("b83412ebfe").ljust(68, bytes(1))
    with machine(tmp_path, image.hex()) as p, p.debugger(
            _binary(native), tmp_path / "game", backend="rust-dos", deterministic=True, native_extensions=native) as d:
        def unexpected(*args, **kwargs):
            pytest.fail("unsafe store reached a mutation")
        for kind in ("self", "ram", "execute"):
            d.layer_patch("store " + kind, "1000:0100", kind="execute", expected_hex="b83412",
                          data_hex="a30201" if kind == "self" else "a34001")
            if kind != "self":
                d.layer_patch("protected " + kind, "1000:0141", kind=kind, expected_hex="00", data_hex="90")
            state = d.status()
            with monkeypatch.context() as guard:
                guard.setattr(d.probe, "native_control", unexpected)
                guard.setattr(d.probe, "write_memory", unexpected)
                with pytest.raises(UnqualifiedBoundary):
                    d.step()
            assert d.status()["state_seq"] == state["state_seq"]
            assert d.memory("1000:0100", length=3)["hex"] == "b83412"
            d.layers([])


@PAIRED
@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize("real_mode", [True, False])
def test_mz_layered_execution_point_preserves_wide_fetch(tmp_path, native, real_mode):
    exe = _binary(native)
    # Establish DS=CS, fetch MOV EAX,imm32 and read its original immediate as data.
    code = bytes.fromhex("0e1f 66b811110000 8b1e0400 ebfe")
    header = struct.pack("<14H", 0x5a4d, 64, 2, 0, 4, 0, 0xffff, 0, 0x1f0, 0, 0, 0, 28, 0)
    image = header.ljust(64, bytes(1)) + code.ljust(512, bytes(1))
    game = tmp_path / "game"
    game.mkdir()
    target = game / "TRIAL.EXE"
    target.write_bytes(image)
    with Project.create(tmp_path / "test.fdb", target) as p:
        p.analyze(max_instructions=20)
        layer = p.debug_layer("wide immediate", kind="execute", patches=[
            dict(address="1000:0004", expected_hex="11110000", data_hex="78563412")])["layer"]
        for rust in (False, True):
            options = dict(backend="rust-dos", deterministic=True, real_mode=real_mode,
                           native_extensions=native) if rust else dict(backend="dosbox")
            with p.debugger(exe if rust else DOSBOX, game, **options) as d:
                if rust:
                    d.step(count=2)
                d.layers([layer])
                point = d.breakpoint("1000:000c", view="layered" if rust else "static")
                hit = d.run(timeout_ms=10000)
                assert hit["outcome"] == "breakpoint"
                regs = d.registers()
                assert int(regs["instruction_pointer"], 16) == 12
                assert int(regs["general"]["eax"], 16) == 0x12345678
                assert int(regs["general"]["ebx"], 16) & 0xffff == 0x1111
                assert d.memory("1000:0000", length=len(code))["hex"] == code.hex()
                if rust:
                    assert hit["stop_reason"]["execution_breakpoint_ids"] == [point["breakpoint_id"]]
                    assert hit["native_fetch_steps"] == int(native) and hit["native_steps"] == 1 + int(native)
                    row, = hit["substitutions"]
                    assert row["native_fetch"] is native and row["execution_bytes"] == "66b878563412"
                    if native:
                        assert row["fetch"]["verified"] and row["fetch"]["substitution"]
    assert target.read_bytes() == image
