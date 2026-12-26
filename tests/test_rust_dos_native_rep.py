"""Partial string handlers, compared at real DOSBox-X stops without paused CPU edits."""

import os
import time
from unittest.mock import Mock

import pytest
from iced_x86 import Decoder

from fdisbull import rust_dos_native_rep as rep
from fdisbull.project import Project
from fdisbull.rust_dos_access import RustDOSAccessMixin, _instruction_plan
from fdisbull.rust_dos_boundary import UnqualifiedBoundary, _registers
from fdisbull.rust_dos_probe import RustDOSEditConflict, RustDOSProbeError
from test_rust_dos_native_range import case as case
from test_rust_dos_rep_restart import MIXED, REVERSE, _check_reference, _trial


NATIVE = os.environ.get("FDISBULL_NATIVE_RUST_DOS_BIN")
PAIRED = pytest.mark.skipif(not (NATIVE and os.environ.get("FDISBULL_DOSBOX")),
                            reason="requires FDISBULL_NATIVE_RUST_DOS_BIN and FDISBULL_DOSBOX")


@pytest.fixture
def group(case, monkeypatch):
    # STD / REP STOSB. The first watched byte is the upper end of
    # the span. Use a nonzero ECX high word to catch accidental edits.
    d, raw = case.d, case.raw
    raw["system"]["segments"]["es"] = raw["system"]["segments"]["cs"].copy()
    raw.update(eax="0000005A", eflags="00000402", ecx="ABCD0003", edi="00000202", eip="00000100", ip="0100")
    start = dict(raw, state_seq=9, stop_seq=8, ecx="ABCD0005", edi="00000204")
    code = bytes.fromhex("f3aa")
    case.before.update(registers=_registers(start), execution_bytes=code.hex(), ram_bytes=code.hex(),
                       project_address="0x100", address=dict(space="segmented", segment="0x1000", offset="0x100"))
    case.after["cs_ip"] = case.stop["cs_ip"] = case.reply["cs_ip"] = "1000:0100"
    case.stop["registers"] = case.reply["registers"] = raw.copy()
    transfer = dict(access="w", order=0, width=1, linear=0x10204, physical=0x10204, value=0x5a,
                    before="45", after="5A", changed=True)
    case.watch.update(rep_group=2, access="w", linear=0x10204, max_steps=1)
    case.hit.update(bytes="F3 AA", first_read=None, reads=0, first_write=transfer, transfer=transfer,
                    rep=dict(before=5, after=3, iterations=2, restarted=True))
    d.probe.registers.side_effect = [start, raw]
    d._raw_status.side_effect = [case.initial, case.after, case.after]
    d._check_access_endpoint = RustDOSAccessMixin._check_access_endpoint.__get__(d)
    d._checked_cpu_write = Mock(side_effect=AssertionError("guest edits are not permitted"))
    d.probe.step = Mock(side_effect=AssertionError("a native REP dispatch may not be replayed"))

    def memory(address, length):
        data = b"ABCZZ" if d.probe.native_control.called else b"ABCDE"
        i = address["offset"] - 0x10200
        return dict(hex=data[i:i + length].hex())

    d.memory.side_effect = memory
    ins = Decoder(16, code, ip=0x100).decode()
    operands, _, _ = _instruction_plan(d, ins, code, case.before["registers"], start)
    resumed = dict(case.before, registers=_registers(raw), state_seq=12, stop_seq=12, icount=1)
    monkeypatch.setattr(rep, "observe", lambda _: resumed)
    case.operands = operands
    case.run = lambda: rep.native_group(d, case.before, operands, time.monotonic() + 5, 2)
    return case


def test_native_group_binds_first_element_and_checks_descending_span(group):
    status, visited = group.run()
    assert status == group.after
    control = group.d.probe.native_control
    control.assert_called_once()
    assert control.call_args.kwargs["if_state_seq"] == 9
    assert control.call_args.args == ("run_data", dict(cs_ip="1000:0100", program=group.initial["stop"]["program"],
                                                      stop_seq=8, expected=[0xf3, 0xaa], max_steps=1, rep_group=2,
                                                      access="w", linear=0x10204, length=1))
    operand, = visited
    assert operand["linear"] == 0x10203 and operand["length"] == 2
    assert operand["before_hex"] == "4445" and operand["after_hex"] == "5a5a"
    receipt = operand["rep_restart"]
    assert receipt["native_restart"] and not receipt["register_edits"] and not receipt["timing_reproduced"]
    assert receipt["remaining_cx"] == 3 and receipt["native_data_op"] == 10
    assert receipt["native_data_access"] == operand["native_data_access"] == group.hit["transfer"]
    group.d._checked_cpu_write.assert_not_called()


def test_operand_drift_refused_before_native_dispatch(group):
    group.operands[0]["before_hex"] = "00" * 5
    with pytest.raises(UnqualifiedBoundary, match="prediction"):
        group.run()
    assert not group.d.closed
    group.d.probe.native_control.assert_not_called()


@pytest.mark.parametrize("fault", ["lost", "remaining", "iterations", "restart", "width", "bytes", "ecx", "operand", "group"])
def test_native_group_never_replays_uncertain_execution(group, fault):
    if fault == "lost":
        group.d.probe.native_control.side_effect = TimeoutError("lost reply")
    elif fault == "group":
        group.watch["rep_group"] = 1
    elif fault == "remaining":
        group.hit["rep"]["after"] = 4
    elif fault == "iterations":
        group.hit["rep"]["iterations"] = 2.0
    elif fault == "restart":
        group.hit["rep"]["restarted"] = False
    elif fault == "width":
        group.hit["transfer"]["width"] = 2
    elif fault == "bytes":
        group.hit["bytes"] = "F3 AB"
    elif fault == "ecx":
        group.stop["registers"]["ecx"] = group.raw["ecx"] = "00000003"
    else:
        # The watch sees the right byte, but the second store is wrong.
        group.d.memory.side_effect = [dict(hex="4445"), dict(hex="5a"), dict(hex="445a")]
    with pytest.raises((TimeoutError, RustDOSProbeError, UnqualifiedBoundary)):
        group.run()
    assert group.d.closed
    group.d.probe.native_control.assert_called_once()
    group.d.probe.step.assert_not_called()
    group.d._checked_cpu_write.assert_not_called()


@pytest.mark.parametrize("moved", [False, True])
def test_only_verified_unmoved_refusal_remains_open(group, moved):
    group.d.probe.native_control.side_effect = RustDOSEditConflict("stale")
    group.d._raw_status.side_effect = [group.initial, group.after if moved else group.initial]
    with pytest.raises(RustDOSEditConflict):
        group.run()
    assert group.d.closed is moved
    group.d.probe.native_control.assert_called_once()


def _native_rows(project, game, end_ip, view, boundaries=None):
    rows = []
    restarts = 0
    with project.debugger(NATIVE, game, backend="rust-dos", deterministic=True, native_extensions=True) as d:
        assert d._native_feature("run_data_rep_group_v1")
        point = d.breakpoint("1000:0180", access="rw", length=64, view=view, rep_boundaries=boundaries)
        assert point["timing_reproduced"] is False
        d.probe.write_registers = Mock(side_effect=AssertionError("native groups must not edit guest registers"))
        for _ in range(32):
            result = d.run(timeout_ms=10000)
            assert result["outcome"] == "breakpoint" and result["breakpoint_id"] == point["breakpoint_id"]
            assert result["timing_reproduced"] is False
            regs = d.registers()
            ip = int(regs["instruction_pointer"], 16)
            values = [int(regs["general"][name], 16) & 0xffff
                      for name in ("eax", "ebx", "ecx", "edx", "esi", "edi", "esp")]
            rows.append((ip, values, d.memory("1000:0180", length=64)["hex"]))
            if result["rep_restarts"]:
                restart, = result["rep_restarts"]
                restarts += 1
                assert result["stop_reason"]["data_access"]["rep_restart"] == restart
                assert result["stop"]["native_restart"] and restart["native_restart"]
                assert result["stop"]["registers_stage"] == "after-native-REP-group"
                assert restart["register_edits"] == [] and restart["timing_reproduced"] is False
                assert restart["remaining_cx"] == values[2] == restart["original_cx"] - restart["executed"]
                assert restart["restart_ip"] == ip and restart["restart_state_seq"] == result["status"]["state_seq"]
                watch = result["status"]["stop"]["data_watch"]
                assert restart["native_data_op"] == watch["op"]
                assert restart["native_data_access"] == watch["hit"]["transfer"]
                if view == "rep-boundary":
                    assert restart["requested_boundary"] == dict(address=hex(0x10000 + ip), remaining_cx=values[2])
                else:
                    assert restart["executed"] == (1 if view == "rep-element" else 4)
            if ip == end_ip:
                assert restarts
                d.probe.write_registers.assert_not_called()
                return rows
    pytest.fail("Missing final bounded native stop")


@PAIRED
@pytest.mark.parametrize("image,end_ip,restart_pcs", [
    (MIXED, 0x11b, {0x120, 0x12b}), (REVERSE, 0x12b, {0x116, 0x120, 0x129}),
], ids=["mixed", "descending"])
def test_native_rep_stops_match_dosbox_and_requested_counts(tmp_path, image, end_ip, restart_pcs):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "STRINGS.COM"
    binary.write_bytes(image)
    with Project.create(tmp_path / "strings.fdb", binary, image="com") as project:
        project.analyze()
        reference = _trial(project, game, "dosbox", end_ip)
        grouped = _native_rows(project, game, end_ip, "dosbox-rep")
        elements = _native_rows(project, game, end_ip, "rep-element")
        _check_reference(reference, grouped, elements, restart_pcs)
        cuts = [dict(address=f"1000:{ip:04x}", remaining_cx=regs[2])
                for ip, regs, _ in reference if ip in restart_pcs]
        assert _native_rows(project, game, end_ip, "rep-boundary", cuts) == reference


def test_rep_rejects_retyped_final_watch_after_operand_readback(group):
    from copy import deepcopy

    final = deepcopy(group.after)
    final["stop"]["data_watch"]["steps"] = True
    group.d._raw_status.side_effect = [group.initial, group.after, final]
    with pytest.raises(UnqualifiedBoundary):
        group.run()
    assert group.d.closed
    group.d.probe.native_control.assert_called_once()
