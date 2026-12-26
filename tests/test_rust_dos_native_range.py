"""Bind native DOS range hits to one control, one instruction and its paused readback."""

from contextlib import contextmanager
import os
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from fdisbull import rust_dos_native_range as ranges
from fdisbull.rust_dos_probe import RustDOSEditConflict, RustDOSProbeError
from test_rust_dos_layers import machine


NATIVE = os.environ.get("FDISBULL_NATIVE_RUST_DOS_BIN")
LIVE = pytest.mark.skipif(not NATIVE, reason="requires FDISBULL_NATIVE_RUST_DOS_BIN")
ADD = "8306000200"  # ADD WORD [0200h], 0
MOVSW = "fc be0002 bf0102 b90200 f3a5"


def _operand(mode, order, address=0x10200, value=0x2211, before="11 22", after="11 22"):
    return dict(access=mode, order=order, linear=address, physical=address, width=2,
                value=value, before=before, after=after, changed=before != after)


@pytest.fixture
def case(monkeypatch):
    program = dict(name="LOOP.COM", entry="1000:0100", psp="1000")
    initial = dict(instance="0123456789abcdef", program=program["name"], current_psp="1000", cpu_mode="real",
                   state_seq=9, stop_seq=8, icount=0, paused=True, quiescent=True, cpu_state="Running",
                   cs_ip=program["entry"], stop=dict(seq=8, program=program), activity=dict(emulated_ns=10000000),
                   op=None, input_queue=0, watchpoints=0, breakpoints=0, trace=dict(enabled=False, active=False))
    before = dict(initial, ram_bytes=ADD, execution_bytes=ADD, registers=dict(cs=0x1000, eip=0x100, eflags=2))
    monkeypatch.setattr(ranges, "observe", lambda _: before)
    point = dict(breakpoint_id="access:range", access="w", linear=0x10201, length=1, max_steps=8, view="native")
    read, write = _operand("r", 0), _operand("w", 1)
    hit = dict(reads=1, writes=1, first_read=read, first_write=write, transfer=write,
               cs_ip=program["entry"], bytes=ADD)
    watch = dict(op=10, stop_seq_before=8, icount_before=0, linear=point["linear"], length=1, access="w",
                 max_steps=8, until_ms=None, steps=1, verified=True, interrupted=None, hit=hit)
    raw = dict.fromkeys("eax ebx ecx edx esi edi esp ebp cr0".split(), "00000000")
    raw.update(cs="1000", ds="1000", es="1000", ss="1000", fs="0000", gs="0000", eflags="00000002",
               ip="0105", eip="00000105", state_seq=12, stop_seq=12,
               system=dict(mode="real", code32=False, segments=dict(cs=dict(
                   selector="1000", attr="009B", base="00010000", limit="0000FFFF"))))
    stop = dict(reason="data_access", op=10, seq=12, type="paused", data_watch=watch,
                registers=raw.copy(), icount=1, cs_ip="1000:0105", emu_ns=11000000)
    reply = dict(stop, stop=stop, paused=True, stop_seq=12, state_seq=12)
    after = dict(initial, stop=stop, stop_seq=12, state_seq=12, cs_ip=stop["cs_ip"], icount=1,
                 activity=dict(emulated_ns=11000000))
    probe = SimpleNamespace(native_control=Mock(return_value=reply), registers=Mock(return_value=raw))
    d = SimpleNamespace(initial_stop=initial, probe=probe, closed=False, run_id="range", backend_name="rust-dos",
                        runtime_base=0x10100, module_size=512, delta=0x10000, deterministic=True,
                        _access_points={"range": point}, _native_feature=lambda name: name == "run_data_range_v1",
                        _guest_ns=lambda s: s["activity"]["emulated_ns"], _raw_status=Mock(return_value=after),
                        _execution_event=Mock(), memory=Mock(return_value={"hex": "1122"}))
    d._close_after_error = lambda error: setattr(d, "closed", True)

    def run(*, requested=None, guest_ms=None):
        now = time.monotonic()
        return ranges.run_range(d, initial, point, started=now, deadline=now + 5, requested=requested,
                                guest_ms=guest_ms, fast_forward=False)

    return SimpleNamespace(d=d, point=point, before=before, raw=raw, reply=reply, stop=stop, watch=watch, hit=hit,
                           after=after, initial=initial, run=run)


@pytest.mark.parametrize("fault", ["word", "system", "typed-match", "final-pause"])
def test_single_range_checks_live_aliases_and_typed_copies(case, fault):
    from copy import deepcopy

    if fault == "word":
        case.raw["ax"] = case.stop["registers"]["ax"] = "ABCD"
    elif fault == "system":
        case.raw["cr0"] = "00000010"
    elif fault == "typed-match":
        case.reply["data_watch"] = dict(case.watch, verified=1)
    else:
        final = deepcopy(case.after)
        final["stop"]["data_watch"]["verified"] = 1
        case.d._raw_status.side_effect = [case.after, final]
    with pytest.raises(RustDOSProbeError):
        case.run()
    assert case.d.closed
    case.d.probe.native_control.assert_called_once()


def test_same_value_rmw_selects_second_transfer_and_binds_initial_revision(case):
    result = case.run()
    call = case.d.probe.native_control.call_args
    assert call.args == ("run_data", dict(cs_ip="1000:0100", program=case.initial["stop"]["program"], stop_seq=8,
                                          expected=list(bytes.fromhex(ADD)), linear=0x10201, length=1,
                                          access="w", max_steps=8))
    assert call.kwargs["if_state_seq"] == 9 and 0 < call.kwargs["timeout"] <= 5
    access = result["stop_reason"]["data_access"]
    assert result["outcome"] == "breakpoint" and result["steps"] == 1
    assert access["native_data_access"] == case.hit["first_write"]
    assert access["native_data_op"] == 10 and access["execution_bytes"] == ADD
    assert not access["changed"] and not access["hardware_bus_observed"]
    case.d.probe.native_control.assert_called_once()


@pytest.mark.parametrize("mode,code", [("r", "a10002"), ("w", "a30002")])
def test_ordinary_word_operand_overlaps_watched_high_byte(case, mode, code):
    case.before.update(ram_bytes=code, execution_bytes=code)
    case.point["access"] = case.watch["access"] = mode
    case.stop["cs_ip"] = case.reply["cs_ip"] = case.after["cs_ip"] = "1000:0103"
    for regs in (case.raw, case.stop["registers"]):
        regs.update(ip="0103", eip="00000103", eax="00002211")
    transfer = _operand(mode, 0)
    case.hit.update(bytes=code, transfer=transfer, reads=int(mode == "r"), writes=int(mode == "w"),
                    first_read=transfer if mode == "r" else None, first_write=transfer if mode == "w" else None)
    access = case.run()["stop_reason"]["data_access"]
    assert (access["linear"], access["length"], access["access"]) == (0x10200, 2, mode)
    case.d.probe.native_control.assert_called_once()
    case.d.memory.assert_called_once_with({"space": "linear", "offset": 0x10200}, length=2)


@pytest.mark.parametrize("fault", [
    "lost", "superseded", "op", "source", "bool_count", "target", "steps", "registers", "readback",
    "order", "direction", "physical", "value", "changed", "bytes", "selection",
])
def test_unconfirmed_operation_closes_without_replay(case, fault):
    d = case.d
    write = case.hit["first_write"]
    if fault == "lost":
        d.probe.native_control.side_effect = TimeoutError("reply lost")
    elif fault == "superseded":
        case.reply["superseded_by"] = 11
    elif fault == "op":
        case.watch["op"] = 11
    elif fault == "source":
        case.watch["stop_seq_before"] = 7
    elif fault == "bool_count":
        case.watch["icount_before"] = False
    elif fault == "target":
        case.watch["linear"] += 1
    elif fault == "steps":
        case.watch["steps"] = 2
    elif fault == "registers":
        case.raw["edi"] = "00000200"
    elif fault == "readback":
        d.memory.return_value = {"hex": "ff22"}
    elif fault == "selection":
        case.hit["transfer"] = case.hit["first_read"]
    elif fault == "bytes":
        case.hit["bytes"] = "8306"
    else:
        write.update({"order": dict(order=0), "direction": dict(access="r"), "physical": dict(physical=3),
                      "value": dict(value=0x2311), "changed": dict(changed=True)}[fault])
    with pytest.raises((TimeoutError, RustDOSProbeError)):
        case.run()
    d.probe.native_control.assert_called_once()
    d._execution_event.assert_not_called()
    assert d.closed


@pytest.mark.parametrize("replacement", [
    dict(state_seq=13), dict(activity=dict(emulated_ns=12000000)), dict(op=15), dict(input_queue=1),
    dict(current_psp="2000"), dict(cpu_mode="v86"), dict(quiescent=False),
])
def test_replaced_pause_after_memory_readback_closes_without_retry(case, replacement):
    case.d._raw_status.side_effect = [case.after, dict(case.after, **replacement)]
    with pytest.raises(RustDOSProbeError):
        case.run()
    assert case.d.closed
    case.d.probe.native_control.assert_called_once()
    case.d._execution_event.assert_not_called()


@pytest.mark.parametrize("moved", [False, True])
def test_stale_precondition_preserves_only_unchanged_pause(case, moved):
    case.d.probe.native_control.side_effect = RustDOSEditConflict("stale")
    case.d._raw_status.return_value = case.after if moved else case.initial
    with pytest.raises(RustDOSEditConflict):
        case.run()
    assert case.d.closed is moved
    case.d.probe.native_control.assert_called_once()
    case.d.probe.registers.assert_not_called()


@pytest.mark.parametrize("reason,outcome,requested", [
    ("data_interrupted", "data_interrupted", None), ("request", "paused", None),
    ("data_limit", "instruction_budget", None), ("data_limit", "step", 1), ("time", "guest_time", None),
])
def test_verified_non_hit_terminates_without_fallback(case, reason, outcome, requested):
    case.stop["reason"] = case.reply["reason"] = reason
    case.watch["hit"] = None
    if reason == "data_interrupted":
        case.watch.update(verified=False, interrupted="unqualified instruction or changed execution context")
    elif reason == "data_limit":
        case.watch["max_steps"] = 1
        if requested is None:
            case.point["max_steps"] = 1
    elif reason == "time":
        case.watch["until_ms"] = 11
    result = case.run(requested=requested, guest_ms=1 if reason == "time" else None)
    assert result["outcome"] == outcome and result["stop_reason"] is None
    assert result["native_data_watch"] == case.watch and not case.d.closed
    assert result["native_batches"] == result["native_steps"] == 1
    case.d.probe.native_control.assert_called_once()
    case.d.memory.assert_not_called()


@pytest.mark.parametrize("attempts", [1, 2, True])
def test_interrupted_handler_attempt_never_counts_as_a_completed_step(case, attempts):
    case.stop["reason"] = case.reply["reason"] = "data_interrupted"
    case.watch.update(verified=False, interrupted="incomplete or unsupported transfer", hit=None,
                      steps=0, attempted_steps=attempts, max_steps=1)
    if type(attempts) is int and attempts == 1:
        result = case.run(requested=1)
        assert result["outcome"] == "data_interrupted" and not result["completed"]
        assert result["steps"] == 0 and result["native_data_watch"]["attempted_steps"] == 1
        assert not case.d.closed
    else:
        with pytest.raises(RustDOSProbeError):
            case.run(requested=1)
        assert case.d.closed
    case.d.probe.native_control.assert_called_once()


@pytest.mark.parametrize("corrupt", [False, True])
def test_first_matching_read_after_an_unwatched_write(case, corrupt):
    # REP MOVSW from 0200 to 0201 changes 0202 before the first read
    # overlapping 0203. Only the high byte of that read was watched.
    read = _operand("r", 0, 0x10202, 0x4522 if corrupt else 0x4422, "33 44", "22 22")
    write = _operand("w", 1, 0x10203, 0x4422, "44 55", "22 44")
    case.hit.update(bytes="f3a5", first_read=read, first_write=write, transfer=read)
    case.point.update(linear=0x10203, access="r")
    case.d.memory.side_effect = [{"hex": "2222"}, {"hex": "2244"}]
    if corrupt:
        with pytest.raises(RustDOSProbeError):
            ranges._transfers(case.d, case.point, case.hit)
    else:
        assert ranges._transfers(case.d, case.point, case.hit) == read


@contextmanager
def _guest(tmp_path, code):
    image = bytes.fromhex(code + " ebfe").ljust(256, b"\0") + bytes.fromhex("1122334455")
    with machine(tmp_path, image.hex()) as project:
        with project.debugger(NATIVE, tmp_path / "game", backend="rust-dos", deterministic=True,
                              native_extensions=True) as d:
            assert d.status()["capabilities"]["instruction_breakpoints"]["native_range"]["enabled"]
            yield d


@LIVE
@pytest.mark.parametrize("access,which", [("w", "first_write"), ("r", "first_read"), ("rw", "first_read")])
def test_live_unchanged_rmw_and_restore(tmp_path, access, which):
    with _guest(tmp_path, ADD) as d:
        saved = d.save_state()
        point = d.breakpoint("1000:0201", access=access, max_steps=1)
        assert point["view"] == "native" and point["same_value_store"]
        result = d.run()
        assert result["breakpoint_id"] == point["breakpoint_id"] and result["steps"] == 1
        hit = result["native_data_watch"]["hit"]
        assert hit["reads"] == hit["writes"] == 1 and hit["transfer"] == hit[which]
        assert hit["first_read"]["order"] == 0 and hit["first_write"]["order"] == 1
        assert not hit["transfer"]["changed"] and hit["transfer"]["value"] == 0x2211
        d.load_state(saved["artifact"])
        assert d.registers()["ip"] == "0100"
        with pytest.raises(ValueError):
            d.delete_breakpoint(point)
        assert d.step()["icount_delta"] == 1
        assert d.registers()["ip"] == "0105"


@LIVE
def test_live_read_filter_step_limit_and_int_stays_pending(tmp_path):
    with _guest(tmp_path, "a30002 a10002 90 90 cd21") as d:
        d.breakpoint("1000:0201", access="r", view="native", max_steps=8)
        hit = d.run()
        assert hit["steps"] == 2 and hit["native_data_watch"]["hit"]["transfer"]["access"] == "r"
        assert d.registers()["ip"] == "0106"
        step = d.step(2)
        assert step["completed"] and step["outcome"] == "step"
        assert step["native_data_watch"]["max_steps"] == 2
        before = d.status()
        stopped = d.run()
        assert stopped["outcome"] == "data_interrupted" and stopped["steps"] == 0
        assert not stopped["native_data_watch"]["verified"] and stopped["native_data_watch"]["hit"] is None
        assert stopped["status"]["icount"] == before["icount"]
        assert stopped["status"]["cs_ip"] == before["cs_ip"] and before["cs_ip"].endswith(":0108")
        assert d.registers()["project_address"] == "0x10108"


@LIVE
@pytest.mark.parametrize("code,access,offset,length,reads,writes,expected", [
    ("fc bf0002 b90400 b05a f3aa", "w", "0200", 4, 0, 4, "5a5a5a5a55"),
    (MOVSW, "r", "0203", 1, 1, 1, "1111222244"),
])
def test_live_rep_handler_and_overlapping_operand(tmp_path, code, access, offset, length, reads, writes, expected):
    with _guest(tmp_path, code) as d:
        d.breakpoint("1000:" + offset, access=access, length=length, max_steps=8)
        result = d.run()
        hit = result["native_data_watch"]["hit"]
        assert result["outcome"] == "breakpoint" and result["steps"] == 5
        assert (hit["reads"], hit["writes"]) == (reads, writes)
        assert hit["transfer"]["access"] == access
        assert d.memory("1000:0200", length=5)["hex"] == expected
        if code == MOVSW:
            assert hit["transfer"]["order"] == 0 and hit["transfer"]["value"] == 0x4422
            assert bytes.fromhex(hit["transfer"]["before"]) == bytes.fromhex("3344")


@pytest.mark.parametrize("fault", ["pc", "code", "read", "write", "order", "snapshot"])
def test_one_step_range_binds_the_full_scalar_transfer(case, fault):
    # Only the upper byte of ADD word [0200h],0 is watched. Rust still
    # captures the whole operand and the first instruction is guarded.
    read, write = case.hit["first_read"], case.hit["first_write"]
    if fault == "pc":
        case.hit["cs_ip"] = "1000:0101"
    elif fault == "code":
        case.hit["bytes"] = "83 06 00 02 01"
    elif fault == "read":
        read["value"] ^= 1
    elif fault == "write":
        write["value"] ^= 1
    elif fault == "order":
        read["order"], write["order"] = 1, 0
    else:
        write.update(before="10 22", changed=True)
    with pytest.raises(RustDOSProbeError):
        case.run()
    assert case.d.closed
    case.d.probe.native_control.assert_called_once()
    case.d._execution_event.assert_not_called()


def test_later_hit_can_differ_from_the_guarded_first_instruction(case):
    case.before.update(ram_bytes="90", execution_bytes="90")
    case.hit["cs_ip"] = "1000:0101"
    case.watch["steps"] = 2
    case.after["icount"] = case.reply["icount"] = case.stop["icount"] = 2
    case.stop["cs_ip"] = case.reply["cs_ip"] = case.after["cs_ip"] = "1000:0106"
    for regs in (case.raw, case.stop["registers"]):
        regs.update(ip="0106", eip="00000106")
    assert case.run()["steps"] == 2
