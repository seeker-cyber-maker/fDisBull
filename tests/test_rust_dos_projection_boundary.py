"""DOS projection at protected-mode transitions and live breakpoints."""
from unittest.mock import Mock

import pytest

from fdisbull.rust_dos_backend import RustDOSSession


@pytest.fixture
def guest():
    # PMMOUSE-shaped launch and low EIP. This intentionally keeps the
    # erroneous selector*16+EIP within the file-backed COM range.
    d = object.__new__(RustDOSSession)
    d.closed = False
    d.version = {"id": 1}
    d._image_mapping = (dict(image_base=0x10100, module_size=0x3f00), 0x05aa - 0x1000)
    d._relocated_image = bytes.fromhex("90") * 0x3f00
    d.probe = Mock()
    stop = dict(state_seq=44, stop_seq=42)
    d.probe.status.return_value = dict(stop, icount=213, paused=True, program="PMMOUSE.COM",
                                       cpu_mode="real", cs_ip="05AA:0100")
    cs = dict(selector="05AA", base="00005AA0", attr="0093", limit="0000FFFF")
    ds = dict(selector="0010", base="00000000", attr="C093", limit="FFFFFFFF")
    d.probe.registers.return_value = dict(stop, cr0="00000010", eflags="00000002",
                                          eip="00000100", ip="0100", cs="05AA", ds="0010",
                                          system=dict(mode="real", code32=False, segments=dict(cs=cs, ds=ds)))
    d.probe.memory.return_value = dict(stop, base64="kA==")
    return d


@pytest.mark.parametrize("address", [
    dict(space="segmented", segment="0008", offset="00005C87"),
    dict(space="linear", offset="00005C87"),
])
def test_live_protected_pc_inside_original_dos_range_is_not_projected(guest, address):
    status = guest.probe.status.return_value
    status.update(cpu_mode="protected", cs_ip="0008:5C87")
    raw = guest.probe.registers.return_value
    raw.update(cs="0008", ip="5C87", eip="00005C87", cr0="80000011")
    raw["system"].update(mode="protected", code32=True)
    raw["system"]["segments"]["cs"].update(selector="0008", base="00000000", limit="FFFFFFFF", attr="C09B")
    assert guest.project_address(address) is None


def test_real_mode_uses_observed_data_cache_after_clearing_pe(guest):
    # Real CS has been reloaded but DS retains its protected-mode flat base.
    assert guest.registers()["project_address"] == "0x10100"
    with pytest.raises(ValueError, match="segment|paragraph"):
        guest.memory("DS:0600", length=1)
    guest.probe.memory.assert_not_called()
    ds = guest.probe.registers.return_value["system"]["segments"]["ds"]
    ds.update(base="00000100", limit="0000FFFF", attr="0093")
    assert guest.memory("DS:0600", length=1)["hex"] == "90"
    guest.probe.memory.return_value["state_seq"] += 1
    with pytest.raises(ValueError, match="different stops"):
        guest.memory("DS:0600", length=1)


def test_live_qualification_does_not_change_an_earlier_verified_fetch(guest):
    guest.probe.status.return_value.update(cpu_mode="protected", cs_ip="0008:5C87")
    row = dict(cs="05AA", ip="0100", eip="00000100", eflags="00023202",
               icount=1, code32=False, bytes="90")
    assert guest._project_trace_entry(row, None) == "verified"
    assert row["project_address"] == "0x10100"
    guest.probe.registers.assert_not_called()
    guest.probe.status.assert_not_called()


def test_step_over_keeps_owned_breakpoint_when_callee_switches_to_protected(guest):
    # A flat selector break at 0008:00005C87 has native address 05C87,
    # not (8 * 16) + 0x5C87. Exercise the actual endpoint verifier.
    from fdisbull.rust_dos_boundary import _registers
    from fdisbull.rust_dos_step import _endpoint

    raw = dict.fromkeys(("eax", "ebx", "ecx", "edx", "esi", "edi", "ebp", "esp"), "00000000")
    raw.update(dict.fromkeys(("ds", "es", "ss", "fs", "gs"), "0010"))
    raw.update(cs="05AA", ip="0100", eip="00000100", eflags="00000002")
    old = dict(state_seq=5, stop_seq=5, icount=0, registers=_registers(raw), execution_bytes="e80200")
    fetch = dict(raw, code32=False, icount=0, bytes="E8 02 00")
    code = dict(selector="0008", base="00000000", attr="C09B", limit="FFFFFFFF")
    system = dict(mode="protected", code32=True, cpl=0, cr3="00000000",
                  cr4="00000000", segments=dict(cs=code))
    raw.update(cs="0008", ip="5C87", eip="00005C87", cr0="00000011", system=system)
    keys = dict(state_seq=10, stop_seq=10)
    fields = dict(op=31, reason="breakpoint", cs_ip="0008:5C87", registers=raw,
                  breakpoint="05C87", icount=14)
    reply = dict(fields, **keys, paused=True, req=31, seq=9)
    stop = dict(fields, type="paused", cause=31, seq=10)
    status = dict(keys, cpu_mode="protected", cs_ip="0008:5C87", paused=True, quiescent=True,
                  stop=stop, program="PMMOUSE.COM", icount=14, breakpoints=1, watchpoints=0,
                  trace=dict(enabled=False, active=False, total_recorded=1))
    guest.probe.status.return_value = status
    guest.probe.registers.return_value = dict(raw, **keys)
    guest.probe.trace_query.return_value = dict(keys, count=1, next=1, dropped=0, truncated=False, entries=[fetch])
    guest.probe._json_request.return_value = dict(op=31, kind="step_over", state="stopped",
                                                 start_seq=9, end_seq=10, end=stop, stop=stop)
    guest._native_control_ids = lambda: {"05C87"}
    actual, regs = _endpoint(guest, reply, old, {"05C87"}, 0)
    assert actual == status and regs["eip"] == 0x5c87
    assert guest.project_address(dict(space="segmented", segment="0008", offset="5C87")) is None


@pytest.mark.parametrize("mode", ["real", "v86"])
def test_live_projection_requires_current_matching_stop(guest, mode):
    status = guest.probe.status.return_value
    raw = guest.probe.registers.return_value
    status["cpu_mode"] = raw["system"]["mode"] = mode
    if mode == "v86":
        raw.update(eflags="00020202", cr0="00000011")
        raw["system"]["segments"]["cs"]["attr"] = "00F3"
    address = dict(space="segmented", segment="05AA", offset="0100")
    assert guest.project_address(address) == "0x10100"
    assert guest.project_address(dict(space="linear", offset="05BA0")) == "0x10100"
    raw["state_seq"] += 1
    assert guest.project_address(address) is None
    raw["state_seq"] -= 1
    status["program"] = ""
    assert guest.project_address(address) is None


@pytest.mark.parametrize("real", [False, True])
def test_named_dos_segments_retain_their_paragraphs_at_entry(tmp_path, real):
    from test_rust_dos_step_over import _guest

    with _guest(tmp_path, real_mode=real) as d:
        for name in ("CS", "DS", "SS", "ES"):
            assert d.memory(f"{name}:0100", length=3)["hex"] == "e80200"
        cs = d.registers()["cs"]
        assert d.project_address(dict(space="segmented", segment=cs, offset="0100")) == "0x10100"


def test_live_over_switches_to_flat_protected_callee(tmp_path):
    from test_rust_dos_protected_binding import PROGRAM, _BOOT
    from test_rust_dos_step_over import _guest

    # The flat entry still lives at DOS offset 0140, now with CS=0008.
    # Stop there with the caller's permanent breakpoint still installed.
    machine = bytes.fromhex("e80500 ebfe 909090") + _BOOT
    assert len(machine) <= 0x40
    machine = machine.ljust(0x40, b"\0") + PROGRAM[0x40:]
    with _guest(tmp_path, machine.hex(), real_mode=True) as d:
        address = int(d.registers()["cs"], 16) * 16 + 0x140
        linear = dict(space="linear", offset=address)
        assert d.project_address(linear) == "0x10140"
        bp = d.breakpoint(linear)
        result = d.step(mode="over", timeout_ms=5000)
        assert not result["completed"] and result["outcome"] == "breakpoint"
        assert result["breakpoint_id"] == bp["breakpoint_id"]
        regs = d.registers()
        assert regs["cpu_mode"] == "protected" and int(regs["cs"], 16) == 8
        assert int(regs["eip"], 16) == address
        assert regs["project_address"] is None and d.project_address(linear) is None
        assert d.project_address(dict(space="segmented", segment=8, offset=address)) is None
        d.delete_breakpoint(bp["breakpoint_id"])
