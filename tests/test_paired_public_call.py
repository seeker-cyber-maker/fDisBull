"""Host-only controls for the paired near-CALL receipt comparisons."""
from copy import deepcopy

import pytest

from test_paired_public_call_native import _check_over, _script_results


def _registers(ip, sp):
    return dict(cs="1234", ds="1234", ss="1234", ip=hex(ip), general=dict(esp=hex(sp)))


@pytest.mark.parametrize("qemu", [False, True])
@pytest.mark.parametrize("operator", [None, "user"])
def test_return_needs_the_right_control_stack_and_stop(qemu, operator):
    entry = _registers(0x100, 0xfffe)
    registers = _registers(0x114, 0xfffc) if operator else _registers(0x103, 0xfffe)
    hit = operator or "temporary"
    if qemu:
        result = dict(mode="over", timed_out=False, format="fdisbull-machine-step-over-1",
                      kind="call", count=1, step_over_completed=not operator, outcome="breakpoint",
                      control=dict(breakpoint_id="temporary", released=True),
                      native_result=dict(outcome="breakpoint", registers=registers, breakpoints=[hit]))
    else:
        result = dict(mode="over", timed_out=False, backend="dosbox", requested_steps=1,
                      completed=not operator, steps=int(not operator), registers=registers,
                      outcome="breakpoint" if operator else "step",
                      return_point=dict(breakpoint_id="temporary", released_by="breakpoints.delete"),
                      stop_reason=dict(kind="breakpoint", breakpoint_id=hit))
    actual = _check_over(result, entry, qemu, operator)
    assert actual == ((0x114, 2) if operator else (0x103, 0))

    for fault in ("stack", "ip", "control", "leaked", "timeout", "completion"):
        changed = deepcopy(result)
        stop = changed["native_result"] if qemu else changed
        if fault == "stack":
            stop["registers"]["general"]["esp"] = "0x4000"
        elif fault == "ip":
            stop["registers"]["ip"] = "0x107"
        elif fault == "control":
            if qemu:
                stop["breakpoints"] = ["unrelated"]
            else:
                stop["stop_reason"]["breakpoint_id"] = "unrelated"
        elif fault == "leaked":
            if qemu:
                changed["control"]["released"] = False
            else:
                changed["return_point"]["released_by"] = "session_close"
        elif fault == "timeout":
            changed["timed_out"] = True
        else:
            changed["step_over_completed" if qemu else "completed"] = bool(operator)
        with pytest.raises(AssertionError):
            _check_over(changed, entry, qemu, operator)


def test_failed_call_script_retains_only_the_first_receipt():
    saved = {"sha256": "a" * 64}
    receipt = dict(outcome="breakpoint")
    report = dict(ok=False, script_sha256=saved["sha256"], requested_steps=2, completed_steps=0,
                  error=dict(index=0), steps=[dict(ok=False, result=receipt)])
    assert _script_results(report, saved, True) == (receipt, None)
    for invalid in (dict(script_sha256="b" * 64), dict(completed_steps=1),
                    dict(steps=[*report["steps"], dict(ok=True, result={})])):
        with pytest.raises(AssertionError):
            _script_results({**report, **invalid}, saved, True)
