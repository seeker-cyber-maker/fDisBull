"""Original accumulator MOVs with interpreter transfer and independent RAM evidence."""
import os

import pytest

from fdisbull.rust_dos_access import _verify_mov_access
from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from fdisbull.rust_dos_probe import RustDOSProbeError
from test_rust_dos_layers import machine


NATIVE = os.environ.get("FDISBULL_NATIVE_RUST_DOS_BIN")
LIVE = pytest.mark.skipif(not NATIVE, reason="requires FDISBULL_NATIVE_RUST_DOS_BIN")
# Each tuple is one unprefixed instruction, its direction, memory before/after and resulting AX.
TRANSFERS = (
    ("a14001", "r", "3412", "3412", 0x1234),
    ("a04201", "r", "56", "56", 0x1256),
    ("a24201", "w", "56", "56", 0x1256),
    ("a24301", "w", "78", "56", 0x1256),
    ("a34401", "w", "5612", "5612", 0x1256),
    ("a34601", "w", "0000", "5612", 0x1256),
)
CODE = bytes.fromhex("".join(row[0] for row in TRANSFERS) + "ebfe")
PROGRAM = CODE.ljust(0x40, b"\0") + bytes.fromhex("3412567856120000")


def _evidence(linear, direction, old, new):
    return dict(linear=linear, physical=linear, width=len(bytes.fromhex(new)), access=direction,
                value=int.from_bytes(bytes.fromhex(new), "little"), changed=old != new,
                before=bytes.fromhex(old).hex(" ").upper(), after=bytes.fromhex(new).hex(" ").upper())


@pytest.mark.parametrize("code,direction,old,new,ax", TRANSFERS)
def test_mov_receipt_requires_matching_operand(code, direction, old, new, ax):
    address = 0x10000 + int.from_bytes(bytes.fromhex(code)[1:], "little")
    observed = _evidence(address, direction, old, new)
    operand = dict(linear=address, length=len(new)//2, access=direction, before_hex=old, after_hex=new)
    _verify_mov_access(dict(op=42, data=observed), [operand])
    assert operand["native_data_op"] == 42
    assert operand["native_data_access"] == observed and operand["native_data_access"] is not observed
    assert observed["value"] == ax & ((1 << (8 * operand["length"])) - 1)


@pytest.mark.parametrize("change", [
    dict(linear=0x10141), dict(physical=0x10141), dict(width=True), dict(width=2), dict(value=True),
    dict(value=2), dict(before="11"), dict(after="00"), dict(before=None), dict(after=1),
    dict(access="r"), dict(changed=1), dict(changed=False),
])
def test_inconsistent_mov_receipt_is_never_attached(change):
    operand = dict(linear=0x10140, length=1, access="w", before_hex="00", after_hex="01")
    observed = _evidence(operand["linear"], "w", "00", "01")
    with pytest.raises(UnqualifiedBoundary):
        _verify_mov_access(dict(op=42, data={**observed, **change}), [operand])
    assert "native_data_access" not in operand and "native_data_op" not in operand


@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize("real_mode", [True, False])
def test_moffs_reads_and_both_kinds_of_stores(tmp_path, native, real_mode, monkeypatch):
    exe = NATIVE if native else os.environ.get("RUST_DOS_BIN")
    if not exe:
        pytest.skip("requires FDISBULL_NATIVE_RUST_DOS_BIN" if native else "requires RUST_DOS_BIN")
    with machine(tmp_path, PROGRAM.hex()) as p, p.debugger(
            exe, tmp_path / "game", backend="rust-dos", deterministic=True,
            real_mode=real_mode, native_extensions=native) as d:
        point = d.breakpoint("1000:0140", length=8, access="rw", view="instruction")
        previous = d.status()
        assert previous["cpu_mode"] == ("real" if real_mode else "v86")
        calls = []
        dispatch = d.probe.native_control

        def record(action, payload, **kwargs):
            calls.append((action, payload, kwargs["if_state_seq"]))
            return dispatch(action, payload, **kwargs)

        monkeypatch.setattr(d.probe, "native_control", record)
        for i, (code, direction, old, new, ax) in enumerate(TRANSFERS):
            hit = d.run(timeout_ms=5000)
            assert hit["outcome"] == "breakpoint" and hit["breakpoint_id"] == point["breakpoint_id"]
            assert hit["steps"] == 1 and hit["access_view"] == "instruction"
            status = hit["status"]
            assert status["icount"] == previous["icount"] + 1
            assert status["stop_seq"] > previous["stop_seq"]
            assert int(d.registers()["ip"], 16) == 0x103 + 3*i
            assert int(d.registers()["ax"], 16) == ax
            access = hit["stop_reason"]["data_access"]
            assert access["execution_bytes"] == code and access["access"] == direction
            assert (access["before_hex"], access["after_hex"], access["changed"]) == (old, new, old != new)
            assert access["native_fetch"] and access["hardware_bus_observed"] is False
            offset = int.from_bytes(bytes.fromhex(code)[1:], "little")
            assert d.memory(f"1000:{offset:04x}", length=len(new)//2)["hex"] == new
            if native:
                assert len(calls) == i + 1
                action, body, seq = calls[-1]
                assert action == "step_data" and seq == previous["state_seq"]
                assert body["stop_seq"] == previous["stop_seq"] and body["cs_ip"] == previous["cs_ip"]
                assert body["expected"] == list(bytes.fromhex(code)) and "code" not in body
                stop = status["stop"]
                fetch = stop["fetch"]
                assert fetch["verified"] and fetch["dispatched"] and fetch["substitution"] is False
                assert bytes.fromhex(fetch["effective"]) == bytes.fromhex(fetch["expected"]) == bytes.fromhex(code)
                assert access["native_data_op"] == fetch["op"] == stop["op"]
                expected = _evidence(point["linear"] + offset - 0x140, direction, old, new)
                assert access["native_data_access"] == fetch["data"] == expected
            else:
                assert not calls and "native_data_access" not in access and "native_data_op" not in access
            previous = status
        assert d.memory("1000:0100", length=len(CODE))["hex"] == CODE.hex()
        assert d.memory("1000:0140", length=8)["hex"] == "3412565656125612"


@LIVE
def test_native_moffs_rejects_competing_controls_without_moving(tmp_path):
    with machine(tmp_path, PROGRAM.hex()) as p, p.debugger(
            NATIVE, tmp_path / "game", backend="rust-dos", deterministic=True, native_extensions=True) as d:
        before = d.status()
        watch = d.watchpoint("1000:0140")
        with pytest.raises(ValueError, match="isolated"):
            d.breakpoint("1000:0140", access="r", view="instruction")
        d.delete_watchpoint(watch["watchpoint_id"])
        d.breakpoint("1000:0140", access="r", view="instruction")
        with pytest.raises(ValueError, match="isolated"):
            d.breakpoint("1000:0103")
        after = d.status()
        assert all(after[k] == before[k] for k in ("state_seq", "stop_seq", "icount", "cs_ip"))
        hit = d.run(timeout_ms=5000)
        assert hit["stop_reason"]["data_access"]["native_data_access"]["value"] == 0x1234


@LIVE
@pytest.mark.parametrize("failure", ["receipt", "readback"])
def test_native_moffs_uncertain_response_closes_without_replay(tmp_path, monkeypatch, failure):
    with machine(tmp_path, PROGRAM.hex()) as p, p.debugger(
            NATIVE, tmp_path / "game", backend="rust-dos", deterministic=True, native_extensions=True) as d:
        point = d.breakpoint("1000:0140", access="r", length=2, view="instruction")
        calls = []
        dispatch, read = d.probe.native_control, d.memory

        def control(action, *args, **kwargs):
            calls.append(action)
            reply = dispatch(action, *args, **kwargs)
            if failure == "receipt":
                reply["fetch"]["data"]["value"] ^= 1
            return reply

        def memory(address, **kwargs):
            value = read(address, **kwargs)
            if calls and failure == "readback" and address == {"space": "linear", "offset": point["linear"]}:
                return dict(value, hex="ffff")
            return value

        monkeypatch.setattr(d.probe, "native_control", control)
        monkeypatch.setattr(d, "memory", memory)
        with pytest.raises((UnqualifiedBoundary, RustDOSProbeError)):
            d.run(timeout_ms=5000)
        assert calls == ["step_data"] and d.closed
