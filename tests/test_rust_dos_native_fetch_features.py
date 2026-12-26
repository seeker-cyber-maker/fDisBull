"""Feature selection for native carry and logic substitutions without a live CPU."""
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from fdisbull.rust_dos_backend import RustDOSSession
from fdisbull.rust_dos_native_fetch import can_replace
from fdisbull.rust_dos_probe import RustDOSProbe, RustDOSProbeError
from test_rust_dos_native_fetch import _fixture


BASE = "step_fetch_accumulator_v1"
CARRY = "step_fetch_carry_v1"
LOGIC = "step_fetch_logic_v1"
OLDER = {BASE, "step_fetch_reg_v1", "step_fetch_alu_imm_v1",
         "step_fetch_mov_imm_v1", "step_fetch_integer_v1", "step_fetch_store_v1"}


@pytest.mark.parametrize("features,extra", [
    ({BASE}, []), ({BASE, CARRY}, ["adc", "sbb"]),
    ({BASE, LOGIC}, ["and", "or", "xor", "test"]),
    (OLDER | {CARRY, LOGIC}, ["adc", "sbb", "and", "or", "xor", "test"]),
    ({"next_draw", CARRY, LOGIC}, []),
])
def test_negotiated_fetch_families_and_capabilities(tmp_path, features, extra):
    probe = RustDOSProbe(sys.executable, tmp_path, deterministic=True)
    offer = dict(name="rust-dos", api_version=1, instance="0123456789abcdef",
                 features=["ops", "if_state_seq", *sorted(features)])
    probe._json_request = Mock(return_value=offer)
    d = object.__new__(RustDOSSession)
    d.native_extensions, d.deterministic, d.real_mode = True, True, False
    d._viewer = None
    d.probe = SimpleNamespace(capabilities={"input": {}, "timing": {"guest_clock": True}})
    d._native_features = probe.negotiate_native(timeout=1)
    assert d._native_features == (features if BASE in features else {"next_draw"})
    caps = d._capabilities()
    assert caps["native_features"] == sorted(d._native_features)
    layered = caps["instruction_breakpoints"]["layered"]
    old = ["add", "sub", "cmp"] if OLDER <= features else []
    assert layered["accumulator_immediate"] == old + extra
    assert layered["register_direct"] == (["mov"] if old else []) + old + extra
    offer["features"] = ["ops", "if_state_seq", CARRY, LOGIC]
    with pytest.raises(RustDOSProbeError, match="no supported native"):
        probe.negotiate_native(timeout=1)
    assert not probe.native_features and probe.native_instance is None


@pytest.mark.parametrize("feature,direct,byte,word", [
    (CARRY, {0x10, 0x11, 0x12, 0x13, 0x18, 0x19, 0x1a, 0x1b},
     {0x14, 0x1c}, {0x15, 0x1d}),
    (LOGIC, {0x08, 0x09, 0x0a, 0x0b, 0x20, 0x21, 0x22, 0x23,
             0x30, 0x31, 0x32, 0x33, 0x84, 0x85},
     {0x0c, 0x24, 0x34, 0xa8}, {0x0d, 0x25, 0x35, 0xa9}),
])
def test_exact_fetch_extension(feature, direct, byte, word):
    session, before, status, _, calls = _fixture()
    old = OLDER.__contains__
    new = (OLDER | {feature}).__contains__

    def selected(code, enabled, stop=status):
        session._native_feature = enabled
        row = dict(before, execution_bytes=code.hex(), ram_bytes="90" * len(code))
        return can_replace(session, row, stop)

    for op in range(256):
        for operand in range(256):
            code = bytes([op, operand])
            added = op in byte or (op in direct and operand >= 0xc0)
            assert int(selected(code, new)) - int(selected(code, old)) == added, code.hex()
        for operand in (0, 0x80, 0xc0, 0xff):
            code = bytes([op, operand, 0xff])
            assert int(selected(code, new)) - int(selected(code, old)) == (op in word), code.hex()
    for op in direct | byte | word:
        code = bytes([op, 0xe0]) + (b"\x12" if op in word else b"")
        assert selected(code, {BASE, feature}.__contains__)
        assert not selected(code, {feature}.__contains__)
        assert not selected(code, new, dict(status, watchpoints=1))
        assert not selected(code, new, dict(status, input_queue=1))
        assert not selected(code[:-1], new)
        assert not selected(code + b"\x00", new)
        for prefix in (0x26, 0x66, 0x67, 0xf0, 0xf2, 0xf3):
            assert not selected(bytes([prefix]) + code, new)
    assert not calls
