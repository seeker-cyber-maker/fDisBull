"""Native DOSBox-X step boundaries in small authored COMs."""
from contextlib import contextmanager
import os
import time

import pytest

from fdisbull.project import Project


pytestmark = pytest.mark.skipif(not os.environ.get("FDISBULL_DOSBOX"), reason="requires FDISBULL_DOSBOX")
# CALL 0105; JMP $; INC BX; CALL 010a; RET; INC DX; RET
NESTED = "e80200 ebfe 43 e80100 c3 42 c3"


@contextmanager
def _guest(tmp_path, code=NESTED):
    disk = tmp_path / "disk"
    disk.mkdir()
    path = disk / "STEP.COM"
    path.write_bytes(bytes.fromhex(code).ljust(64, b"\x90"))
    with Project.create(tmp_path / "step.fdb", path, image="com") as p:
        p.analyze()
        with p.debugger(os.environ["FDISBULL_DOSBOX"], disk, backend="dosbox") as d:
            yield d


def _ip(d):
    return int(d.registers()["ip"], 16)


def test_into_call_counted_and_return(tmp_path):
    with _guest(tmp_path) as d:
        one = d.step()
        assert one["steps"] == 1 and one["completed"] and one["mode"] == "into"
        assert _ip(d) == 0x105 and one["registers"] == d.registers()
        assert one["stop_reason"]["kind"] == one["outcome"] == "step"
        many = d.step(5)
        assert many["completed"] and many["steps"] == 5 and _ip(d) == 0x103
        assert many["status"] == d.call("session.status")
        assert many["registers"]["state_revision"] == one["status"]["state_revision"] + 5


def test_over_nested_return_releases_point_for_trace_until(tmp_path):
    with _guest(tmp_path) as d:
        before = d.registers()["general"]
        result = d.step(mode="over")
        assert result["completed"] and result["steps"] == 1 and _ip(d) == 0x103
        assert result["outcome"] == "step" and result["mode"] == "over"
        assert result["stop"]["native_kind"] == "breakpoint"
        assert result["stop_reason"]["breakpoint_id"] == result["return_point"]["breakpoint_id"]
        assert d.call("breakpoints.list")["breakpoints"] == []
        assert d.controls()["breakpoints"] == []
        after = result["registers"]["general"]
        assert after["esp"] == before["esp"]
        assert all(int(after[r], 16) == int(before[r], 16) + 1 for r in ("ebx", "edx"))
        exact = d.trace_until({"kind": "register", "register": "ip", "equals": 0x103})
        assert exact["matched"] and exact["steps"] == 0


def test_interruption_keeps_operator_and_leaves_no_hidden_return_stop(tmp_path):
    with _guest(tmp_path) as d:
        bp = d.breakpoint("1000:010a")
        saved = d.controls()
        result = d.step(mode="over")
        assert result["steps"] == 0 and not result["completed"] and result["outcome"] == "breakpoint"
        assert result["stop_reason"]["breakpoint_id"] == bp["breakpoint_id"] and _ip(d) == 0x10a
        assert d.controls() == saved
        d.delete_breakpoint(bp["breakpoint_id"])
        assert d.run(guest_ms=10)["outcome"] == "guest_time" and _ip(d) == 0x103


def test_timeout_pauses_and_deletes_return_point(tmp_path):
    with _guest(tmp_path, "e80200 ebfe ebfe") as d:
        result = d.step(mode="over", timeout_ms=300)
        assert not result["completed"] and result["steps"] == 0 and result["timed_out"]
        assert result["outcome"] == "timeout" and result["status"]["state"] == "stopped"
        assert result["return_point"]["cleanup_pause_requested"]
        assert result["return_point"]["cleanup_pause_confirmed"]
        assert _ip(d) == 0x105 and d.call("breakpoints.list")["breakpoints"] == []
        assert d.step()["completed"]


def test_jump_to_continuation_does_not_prove_a_return(tmp_path):
    with _guest(tmp_path, "e80200 ebfe ebfc") as d:
        result = d.step(mode="over")
        assert result["steps"] == 0 and not result["completed"] and _ip(d) == 0x103
        assert result["outcome"] == "unqualified_return"
        assert d.controls()["breakpoints"] == []


def test_exit_releases_process_instead_of_reporting_return(tmp_path):
    with _guest(tmp_path, "e80200 ebfe b8114ccd21") as d:
        result = d.step(mode="over")
        assert result["steps"] == 0 and not result["completed"]
        assert result["outcome"] == "guest_exit" and result["stop"]["exit_code"] == 17
        assert result["registers"] is None and d.closed


@pytest.mark.parametrize("code", ["cd21", "f3a4", "e2fe", "ff17", "9a00000000", "f4"])
def test_unsafe_over_refuses_before_execution(tmp_path, code):
    with _guest(tmp_path, code) as d:
        before = d.call("session.status")
        with pytest.raises(ValueError):
            d.step(mode="over")
        assert d.call("session.status") == before


def test_conflicts_and_argument_errors_are_non_mutating(tmp_path):
    with _guest(tmp_path) as d:
        for options in (dict(count=True), dict(count=0), dict(count=10001), dict(mode="sideways"),
                        dict(mode="over", count=2), dict(timeout_ms=False)):
            with pytest.raises(ValueError):
                d.step(**options)
        bp = d.breakpoint("1000:0103")
        before = d.call("session.status")
        with pytest.raises(ValueError, match="return"):
            d.step(mode="over")
        assert d.call("session.status") == before
        d.delete_breakpoint(bp["breakpoint_id"])
        d.hook("1000:0105", actions=[dict(op="layers", layers=[])])
        before = d.call("session.status")
        with pytest.raises(ValueError, match="hook"):
            d.step(mode="over")
        assert d.call("session.status") == before


def test_over_ordinary_noncall_and_stop_before_unsupported_instruction(tmp_path):
    with _guest(tmp_path, "40 43 cd21") as d:
        assert d.step(mode="over")["completed"] and _ip(d) == 0x101
        result = d.step(2)
        assert result["steps"] == 1 and not result["completed"]
        assert result["outcome"] == "unqualified_boundary" and _ip(d) == 0x102
        assert d.project.debug_events(d.run_id)["events"][-1]["operation"] == "step"


def test_tsr_is_not_a_return(tmp_path):
    with _guest(tmp_path, "e80200 ebfe ba2000 b82531 cd21") as d:
        result = d.step(mode="over")
        assert result["outcome"] == "guest_tsr" and result["stop"]["exit_code"] == 37
        assert result["steps"] == 0 and result["registers"] is None and d.closed


def test_trace_watch_and_layer_cannot_be_silently_consumed(tmp_path):
    with _guest(tmp_path) as d:
        d.call("trace.start", {"detail": "normal", "instruction_count": 4})
        try:
            with pytest.raises(ValueError, match="trace"):
                d.step(mode="over")
            assert _ip(d) == 0x100 and d.call("trace.read", {"cursor": None, "limit": 1})["active"]
        finally:
            d.call("trace.stop")
        watch = d.breakpoint("1000:0120", access="w")["breakpoints"][0]
        before = d.call("session.status")
        with pytest.raises(ValueError, match="watch"):
            d.step(mode="over")
        assert d.call("session.status") == before
        d.delete_breakpoint(watch["breakpoint_id"])
        d.layer_patch("first", "1000:0100", expected_hex="e8", data_hex="90", kind="execute")
        with pytest.raises(ValueError, match="layer"):
            d.step()
        assert _ip(d) == 0x100


@pytest.mark.parametrize("fault", ["register", "revision", "delete", "continue", "pause"])
def test_lost_or_invalid_mutation_reply_reaps_without_replay(tmp_path, monkeypatch, fault):
    with _guest(tmp_path, "e80200 ebfe ebfe" if fault == "pause" else NESTED) as d:
        call = d.rpc.call
        process = d.rpc.process
        calls = []

        def perturb(method, *args, **kwargs):
            calls.append(method)
            reply = call(method, *args, **kwargs)
            if method == "execution.step" and fault == "register":
                reply["registers"]["general"]["eax"] = "0x0000FFFF"
            elif method == "execution.step" and fault == "revision":
                reply["state_revision"] += 1
            elif method == {"delete": "breakpoints.delete", "continue": "execution.continue",
                            "pause": "execution.pause"}.get(fault):
                raise RuntimeError("lost reply")
            return reply

        monkeypatch.setattr(d.rpc, "call", perturb)
        mode = "into" if fault in ("register", "revision") else "over"
        with pytest.raises((ValueError, RuntimeError), match="readback|revision|lost reply"):
            d.step(mode=mode, timeout_ms=300)
        assert d.closed and process.poll() is not None
        assert calls.count("execution.step") + calls.count("execution.continue") == 1


def test_expired_admission_never_dispatches(tmp_path):
    with _guest(tmp_path) as d:
        before = d.call("session.status")
        receipt = d.step(mode="over", timeout_ms=1)
        assert receipt["timed_out"] and not receipt["completed"] and receipt["steps"] == 0
        assert d.call("session.status") == before and not d.closed


def test_callee_can_invoke_dos_callback_under_normal_continue(tmp_path):
    # Request DOS version, then copy the major version to BL.
    with _guest(tmp_path, "e80200 ebfe b80030 cd21 88c3 c3") as d:
        hit = d.step(mode="over")
        assert hit["completed"] and _ip(d) == 0x103
        values = hit["registers"]["general"]
        assert int(values["ebx"], 16) & 0xff == int(values["eax"], 16) & 0xff != 0


def test_untracked_return_point_refused_and_operator_point_preserved(tmp_path):
    with _guest(tmp_path) as d:
        point = d.call("breakpoints.create", dict(kind="execution", once=False,
                       address=dict(space="segmented", segment=d.registers()["cs"], offset="0x00000103")))
        before = d.call("breakpoints.list")
        with pytest.raises(ValueError, match="controls"):
            d.step(mode="over")
        assert d.call("breakpoints.list") == before and _ip(d) == 0x100
        d.call("breakpoints.delete", {"breakpoint_id": point["breakpoint_id"]})


def test_wrong_control_mapping_refused_before_dispatch(tmp_path, monkeypatch):
    with _guest(tmp_path) as d:
        d.breakpoint("1000:010a")
        call = d.rpc.call

        def inconsistent(method, *args, **kwargs):
            reply = call(method, *args, **kwargs)
            if method == "breakpoints.list":
                reply["breakpoints"][0]["address"]["offset"] = "0x00000105"
            return reply

        monkeypatch.setattr(d.rpc, "call", inconsistent)
        before = d.call("session.status")
        with pytest.raises(ValueError, match="registered"):
            d.step(mode="over")
        assert d.call("session.status") == before


def test_guard_against_non_native_backend_identity(tmp_path, monkeypatch):
    with _guest(tmp_path) as d:
        monkeypatch.setitem(d.metadata, "backend", "dosbox-qemu")
        with pytest.raises(ValueError, match="native DOSBox"):
            d.step()
        assert _ip(d) == 0x100


def test_unsolicited_pause_is_foreign_and_does_not_timeout(tmp_path, monkeypatch):
    with _guest(tmp_path, "e80200 ebfe ebfe") as d:
        call = d.rpc.call

        def interrupt(method, params, **kwargs):
            if method == "execution.wait":
                pause = call("execution.pause", {"session_id": d.session_id})
                params = dict(params, operation_id=pause["operation_id"], timeout_ms=500)
            return call(method, params, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(d.rpc, "call", interrupt)
            result = d.step(mode="over")
        assert not result["timed_out"] and not result["completed"]
        assert result["outcome"] == "foreign_stop" and result["stop_reason"]["kind"] == "pause"
        assert not result["return_point"]["cleanup_pause_requested"]
        assert not result["return_point"]["cleanup_pause_confirmed"]
        assert d.controls()["breakpoints"] == []


@pytest.mark.parametrize("exit_guest", [False, True])
def test_terminal_stop_wins_timeout_race(tmp_path, monkeypatch, exit_guest):
    code = "e80200 ebfe b8114ccd21" if exit_guest else NESTED
    with _guest(tmp_path, code) as d:
        if not exit_guest:
            bp = d.breakpoint("1000:010a")
        call = d.rpc.call
        raced = False

        def delay_terminal(method, *args, **kwargs):
            nonlocal raced
            reply = call(method, *args, **kwargs)
            # Model one stale running response just before the deadline.
            # The real guest has already stopped at a control or exited.
            if method == "execution.wait" and not raced and not reply.get("running"):
                raced = True
                d._rpc_deadline = time.monotonic()
                return dict(running=True, session_id=d.session_id, state_revision=reply["state_revision"] - 1)
            return reply

        monkeypatch.setattr(d.rpc, "call", delay_terminal)
        result = d.step(mode="over")
        assert raced and not result["timed_out"] and not result["completed"]
        assert result["outcome"] == ("guest_exit" if exit_guest else "breakpoint")
        assert not result["return_point"]["cleanup_pause_requested"]
        if not exit_guest:
            assert result["breakpoint_id"] == bp["breakpoint_id"] and _ip(d) == 0x10a


def test_bios_video_and_mouse_returns_use_normal_continue(tmp_path, monkeypatch):
    # Switch to mode 13h, query the mode, then read the DOS mouse.
    # Both stores are deliberately pending at their respective returns.
    code = ("b81300 cd10 b8000f cd10 a33001 "
            "bbffff b9ffff baffff b80300 cd33 891e3201 ebfe")
    with _guest(tmp_path, code) as d:
        call = d.rpc.call
        requests = []

        def record(method, *args, **kwargs):
            requests.append(method)
            return call(method, *args, **kwargs)

        monkeypatch.setattr(d.rpc, "call", record)
        for count, vector, ip in ((1, 0x10, 0x105), (1, 0x10, 0x10a), (5, 0x33, 0x11b)):
            assert d.step(count)["completed"]
            before = d.registers()
            with pytest.raises(ValueError):
                d.step(mode="into")
            assert before == d.registers()
            requests.clear()
            result = d.step(mode="over", timeout_ms=5000)
            assert result["completed"] and result["steps"] == 1 and result["outcome"] == "step"
            assert requests.count("execution.continue") == 1 and "execution.step" not in requests
            assert result["interrupt"] == dict(vector=vector, ax=int(before["general"]["eax"], 16) & 0xffff)
            assert result["return_point"]["released_by"] == "breakpoints.delete"
            assert result["stop_reason"]["breakpoint_id"] == result["return_point"]["breakpoint_id"]
            assert d.controls()["breakpoints"] == []
            after = result["registers"]
            assert after == d.registers() and _ip(d) == ip
            assert after["state_revision"] == before["state_revision"] + 3
            assert after["segments"]["cs"] == before["segments"]["cs"]
            assert after["segments"]["ss"] == before["segments"]["ss"]
            assert after["general"]["esp"] == before["general"]["esp"]
            if ip == 0x10a:
                assert int(after["general"]["eax"], 16) & 0xff == 0x13
                assert d.memory("1000:0130", length=2)["hex"] == "9090"
            if vector == 0x33:
                assert d.memory("1000:0130", length=1)["hex"] == "13"
                assert d.memory("1000:0132", length=2)["hex"] == "9090"
                assert all(int(after["general"][name], 16) & 0xffff != 0xffff for name in ("ebx", "ecx", "edx"))
        assert d.step()["completed"]
        buttons = int(after["general"]["ebx"], 16) & 0xffff
        assert d.memory("1000:0132", length=2)["hex"] == buttons.to_bytes(2, "little").hex()


@pytest.mark.parametrize("setup,opcode", [("b8000f", "cd10"), ("b80300", "cd33")])
def test_interrupt_return_control_ownership_and_no_hidden_stop(tmp_path, setup, opcode):
    # Loop over the query and its continuation again under normal run.
    with _guest(tmp_path, setup + opcode + "43 ebf8") as d:
        d.step()
        conflict = d.breakpoint("1000:0105")
        before = d.call("session.status")
        with pytest.raises(ValueError, match="return point conflicts"):
            d.step(mode="over")
        assert d.call("session.status") == before
        d.delete_breakpoint(conflict["breakpoint_id"])
        operator = d.breakpoint("1000:0106")
        saved = d.controls()
        hit = d.step(mode="over")
        assert hit["completed"] and d.controls() == saved and _ip(d) == 0x105
        run = d.run(guest_ms=50)
        assert run["outcome"] == "breakpoint"
        assert run["session"]["stop_reason"]["breakpoint_id"] == operator["breakpoint_id"]
        d.delete_breakpoint(operator["breakpoint_id"])
        assert d.run(guest_ms=10)["outcome"] == "guest_time"


@pytest.mark.parametrize("code,count", [
    ("b80300 cd10", 1),             # Other mode set
    ("b80000 cd33", 1),             # Mouse reset
    ("b80301 cd33", 1),             # Wrong high byte of AX
    ("b81300 66cd10", 1),           # Operand-size override
    ("b80300 2ecd33", 1),           # Segment prefix
    ("b81300 cd11", 1),             # Another vector
    ("b81300 bc0400 cd10", 2),      # Interrupt frame would wrap SP
    ("b80300 bc0901 cd33", 2),      # Interrupt frame would overwrite INT and return site
    ("b81300 c606090110 cd21", 2),  # Guest changed CD 21 to CD 10
    ("b81300 eb39" + "90"*57 + "cd10", 2),  # No file-backed fallthrough
])
def test_interrupt_over_rejects_unqualified_site_or_service(tmp_path, code, count):
    with _guest(tmp_path, code) as d:
        assert d.step(count)["completed"]
        before = d.call("session.status")
        with pytest.raises(ValueError):
            d.step(mode="over")
        assert d.call("session.status") == before
        assert d.controls()["breakpoints"] == []
