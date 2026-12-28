"""Serial DOSBox-X/QEMU comparison of an authored real-mode CALL and its effects."""
from copy import deepcopy
import hashlib
import os

import pytest

from fdisbull.project import Project
from test_qemu_dosbox_parity_native import (
    _ip, _memory_bytes, _owned_process, _qemu_launch_options, _word, parity_inputs,
)


# 0100 MOV AX,1234h / MOV [130h],AX / MOV BX,3 / ADD AX,BX
# 010B CALL 120h / MOV [132h],AX / INC BX / JMP $
# 0120 INC AX / ADD [130h],AX / INC BX / RET
PROGRAM = (bytes.fromhex("b83412 a33001 bb0300 01d8 e81200 a33201 43 ebfe")
           .ljust(0x20, b"\x90") + bytes.fromhex("40 01063001 43 c3")).ljust(0x34, b"\0")


@pytest.fixture(scope="module", autouse=True)
def require_serial_gate(request):
    if os.environ.get("FDISBULL_REQUIRE_PAIRED_DOS_STEPS") != "1":
        pytest.skip("Requires separately admitted paired DOS steps")
    assert os.environ.get("FDISBULL_REQUIRE_QEMU_DOS_OS") == "1"
    assert request.config.option.maxfail == 1
    assert not getattr(request.config.option, "numprocesses", None)


def _rpc_step(debug, mode, *, qemu):
    result = debug.call("execution.step", {"mode": mode})
    assert "operation_id" not in result
    assert result["session_id"] == result["registers"]["session_id"]
    assert result["state_revision"] == result["registers"]["state_revision"]
    if qemu:
        assert result["state"] == "stopped" and not result["timed_out"]
        assert result["session_id"] == debug.session_id
        assert result["native_result"]["outcome"] == result["outcome"] == result["stop_reason"]["kind"]
        assert result["stop_reason"]["address"] == {
            "space": "linear", "offset": result["registers"]["linear_pc"]}
    status = debug.call("session.status")
    assert status["state"] == "stopped" and status["last_stop"] == result["stop_reason"]
    if qemu:
        # A stopped status can also drain pending native events.
        assert status["state_revision"] >= result["state_revision"]
    else:
        assert status["state_revision"] == result["state_revision"]
    return result


def _into(debug, qemu, ips, *, rpc):
    if qemu and not rpc:
        result = debug.step(mode="into", count=len(ips), timeout_ms=5000)
        if len(ips) > 1:
            assert result["complete"] and not result["timed_out"], result
            assert result["requested_count"] == result["attempted_count"] == result["completed_count"] == len(ips)
            assert result["terminal_stop"] == result["steps"][-1]
            rows = result["steps"]
        else:
            rows = [result]
        stops = [(row["outcome"], _ip(row["registers"])) for row in rows]
    else:
        stops = []
        for ip in ips:
            row = _rpc_step(debug, "into", qemu=qemu)
            stops.append((row["stop_reason"]["kind"], _ip(row["registers"])))
            assert stops[-1] == ("step", ip), row
    assert stops == [("step", ip) for ip in ips]
    return stops


def _over(debug, qemu, base, early, *, rpc):
    point = debug.breakpoint(base + 0x25) if early else None
    saved = deepcopy(debug.breakpoints) if qemu else None
    if qemu and not rpc:
        result = debug.step(mode="over", timeout_ms=5000)
        assert result["step_over_completed"] is (not early), result
        assert result["control"]["released"] and debug.breakpoints == saved
        assert result["outcome"] == result["native_result"]["outcome"] == "breakpoint"
        if early:
            assert point["breakpoint_id"] in result["native_result"]["breakpoints"]
        kind = result["outcome"]
    else:
        result = _rpc_step(debug, "over", qemu=qemu)
        if qemu:
            assert result["step_over_completed"] is (not early)
            assert result["native_result"]["control"]["released"] and debug.breakpoints == saved
        assert _ip(result["registers"]) == (0x125 if early else 0x10E)
        reason = result["stop_reason"]
        assert reason["kind"] == "breakpoint", result
        assert reason.get("breakpoint_id") == (point["breakpoint_id"] if early else None), result
        kind = reason["kind"]
    ip = _ip(debug.registers())
    assert ip == (0x125 if early else 0x10E), result
    if early:
        debug.delete_breakpoint(point["breakpoint_id"])
    return kind, ip


def _exercise(debug, route, qemu, rpc):
    entry = debug.registers()
    cs = _word(entry, "cs")
    sp = _word(entry, "sp", "esp", "rsp")
    assert _ip(entry) == 0x100 and sp >= 2
    assert cs == _word(entry, "ds") == _word(entry, "ss")
    base = cs * 16 + 0x100 if qemu else debug.static_base
    observations = []

    def check(ip, ax, bx, depth, words):
        regs = debug.registers()
        assert cs == _word(regs, "cs") == _word(regs, "ds") == _word(regs, "ss")
        data = _memory_bytes(debug, cs * 16 + 0x130, 4, qemu=qemu)
        state = (_ip(regs), _word(regs, "ax", "eax", "rax"),
                 _word(regs, "bx", "ebx", "rbx") if bx is not None else None,
                 sp - _word(regs, "sp", "esp", "rsp"), data.hex())
        assert state == (ip, ax, bx, depth, words)
        observations.append(state)
        if depth:
            slot = _memory_bytes(debug, cs * 16 + sp - 2, 2, qemu=qemu)
            assert slot == bytes.fromhex("0e01")
            observations.append(slot)

    observations.extend(_into(debug, qemu, [0x103], rpc=rpc))
    check(0x103, 0x1234, None, 0, "00000000")
    observations.extend(_into(debug, qemu, [0x106, 0x109, 0x10B], rpc=rpc))
    check(0x10B, 0x1237, 3, 0, "34120000")
    if route == "into":
        observations.extend(_into(debug, qemu, [0x120], rpc=rpc))
        check(0x120, 0x1237, 3, 2, "34120000")
        observations.extend(_into(debug, qemu, [0x121, 0x125], rpc=rpc))
    else:
        observations.append(_over(debug, qemu, base, route == "early", rpc=rpc))
    if route != "over":
        check(0x125, 0x1238, 3, 2, "6c240000")
        observations.extend(_into(debug, qemu, [0x126, 0x10E], rpc=rpc))
    check(0x10E, 0x1238, 4, 0, "6c240000")
    observations.extend(_into(debug, qemu, [0x111, 0x112], rpc=rpc))
    check(0x112, 0x1238, 5, 0, "6c243812")
    return observations


def _observe(runtime, directory, route, *, qemu, rpc=False):
    directory.mkdir()
    source = directory / "STEPS.COM"
    source.write_bytes(PROGRAM)
    owner = None
    options = dict(_qemu_launch_options(runtime), qemu_clock="virtual", qemu_retrace="precise") if qemu else {"backend": "dosbox"}
    binary = runtime["qemu" if qemu else "dosbox"]
    with Project.create(directory / "steps.fdb", source, image="com") as project:
        project.analyze(max_instructions=32)
        try:
            with project.debugger(str(binary), directory, **options) as debug:
                owner = _owned_process(debug, qemu=qemu)
                assert debug.contexts()["selected"] == ("machine" if qemu else "dos-cpu")
                return _exercise(debug, route, qemu, rpc)
        finally:
            if owner is not None:
                assert owner.poll() is not None
            assert source.read_bytes() == PROGRAM
            assert hashlib.sha256(runtime["boot_image"].read_bytes()).hexdigest() == runtime["boot_sha256"]
            disk = runtime["boot"]
            assert hashlib.sha256(disk["image"].read_bytes()).hexdigest() == disk["prepared_sha256"]


@pytest.mark.parametrize("route", ["into", "over", "early"])
def test_paired_com_steps(tmp_path, parity_inputs, route):
    legacy = _observe(parity_inputs, tmp_path / "legacy", route, qemu=False)
    machine = _observe(parity_inputs, tmp_path / "machine", route, qemu=True)
    assert legacy == machine


@pytest.mark.parametrize("route", ["over", "early"])
def test_paired_step_rpc(tmp_path, parity_inputs, route):
    legacy = _observe(parity_inputs, tmp_path / "legacy", route, qemu=False, rpc=True)
    machine = _observe(parity_inputs, tmp_path / "machine", route, qemu=True, rpc=True)
    assert legacy == machine
