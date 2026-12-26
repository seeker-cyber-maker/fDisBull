"""The same logical result can have different AF evidence on two execution paths."""
from unittest.mock import Mock

import pytest

from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from fdisbull.rust_dos_overlay import RustDOSOverlayMixin, _plan_substitution
from test_rust_dos_native_fetch import _fixture


@pytest.mark.parametrize("code,initial,final,mask", [
    ("a90000", 0x256, 0x246, 0x10),  # TEST AX,0, with only AF changing.
    ("a90000", 0x246, 0x246, 0x10),  # Same flags and unchanged accumulator.
    ("35ffff", 0x213, 0x286, 0x10),  # XOR AX,FFFF, clears incoming CF.
    ("15ffff", 0x203, 0x217, 0),     # ADC AX,FFFF with incoming carry.
    ("1dffff", 0x203, 0x217, 0),     # SBB AX,FFFF with incoming borrow.
])
@pytest.mark.parametrize("corrupt", [False, True])
def test_guarded_logic_and_carry_verify_the_actual_interpreter_flags(code, initial, final, mask, corrupt):
    d, before, start, reply, calls = _fixture()
    d._native_feature = {"step_fetch_accumulator_v1", "step_fetch_logic_v1", "step_fetch_carry_v1"}.__contains__
    d.runtime_base, d.module_size, d._layer_generation = 0x10100, 64, 1
    d._guest_ns = lambda status: status["icount"]
    d._substitution_ranges = RustDOSOverlayMixin._substitution_ranges.__get__(d)
    d._checked_cpu_write = Mock(side_effect=AssertionError("unexpected paused edit"))
    d.probe._request_deadline = None
    before.update(project_address="0x10100", execution_bytes=code)
    before["registers"].update(eax=0x123434b8, eflags=initial)
    # The ordinary paused edit retains undefined flags, even for a TEST
    # that would clear the interpreter's AF and change no defined bit.
    paused, undefined, operands = _plan_substitution(bytes.fromhex(code), before["registers"])
    assert not operands and undefined == mask
    assert paused.get("eflags", initial) == (final | (initial & mask))
    ax = 0xcb47 if code == "35ffff" else 0x34b8
    observed = final ^ ((mask or 1) if corrupt else 0)
    reply["fetch"]["effective"] = bytes.fromhex(code).hex(" ").upper()
    reply["registers"].update(eax=f"1234{ax:04X}", ax=f"{ax:04X}",
                              eflags=f"{observed:08X}", flags=f"{observed:04X}")
    raw = d.probe.registers()
    old = dict(raw, eax="123434B8", ax="34B8", eflags=f"{initial:08X}", flags=f"{initial:04X}",
               eip="00000100", ip="0100", state_seq=9, stop_seq=8)
    current = d._raw_status()
    d.probe.registers = lambda: raw if calls else old
    d._raw_status = lambda: current if calls else start
    if corrupt:
        with pytest.raises(UnqualifiedBoundary, match="flags readback"):
            RustDOSOverlayMixin._apply_substitution(d, before)
        assert d.closed
    else:
        _, row = RustDOSOverlayMixin._apply_substitution(d, before)
        assert row["native_fetch"] and row["undefined_eflags_mask"] == mask
        assert row["changes"].get("eflags", initial) == final
        assert row["changes"].get("eax", 0x123434b8) == 0x12340000 | ax
        assert not d.closed
    assert len(calls) == 1 and calls[0][0] == "step_fetch"
    d._checked_cpu_write.assert_not_called()
