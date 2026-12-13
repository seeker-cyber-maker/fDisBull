"""A requested step count and an operator stop can coincide."""
import pytest

from fdisbull.debug_script import validate_script
from fdisbull.rust_dos_probe import RustDOSProbeError
from test_rust_dos_step_over import _guest


def _script(*steps):
    return {"format": "fdisbull-script-1", "backend": "rust-dos", "steps": list(steps)}


@pytest.mark.parametrize("stop", ["watchpoint", "breakpoint"])
@pytest.mark.parametrize("expected", [None, "step", "observed"])
def test_coincident_step_and_operator_stop_cannot_silently_continue(tmp_path, stop, expected):
    # CALL inner, INC BX, spin. Or MOV [140h],1, INC BX, spin.
    over = stop == "breakpoint"
    code = "e80300 43 ebfe 40 c3" if over else "c606400101 43 ebfe"
    ip = 0x103 if over else 0x105
    with _guest(tmp_path, code) as d:
        if over:
            d.breakpoint("1000:0103")
        else:
            d.watchpoint("1000:0140")
        before = d.registers()["bx"]
        action = dict(op="step", mode="over" if over else "into", **{"as": "edge"})
        if expected:
            action["expect"] = stop if expected == "observed" else expected
        route = _script(action, {"op": "assert", "value": "$edge.outcome", "equals": stop},
                        {"op": "registers"}, {"op": "step"})
        result = d.script(script=route)
        first = result["steps"][0]["result"]
        assert first["completed"] and first["steps"] == first["requested_steps"] == 1
        assert first["outcome"] == stop
        after = d.registers()
        if expected == "observed":
            assert result["ok"] and int(after["bx"], 16) == (int(before, 16) + 1) & 0xffff
        else:
            assert not result["ok"] and not d.closed
            assert result["error"]["index"] == (0 if expected else 3)
            assert int(after["ip"], 16) == ip and after["bx"] == before


def test_bad_step_expectation_fails_before_an_earlier_action():
    with pytest.raises(ValueError, match="expect"):
        validate_script(_script({"op": "step"}, {"op": "step", "expect": "guest_time"}))


@pytest.mark.parametrize("fault", ["icount", "cs_ip", "state_seq", "stop_seq", "op", "registers"])
def test_counted_step_checks_the_stopped_cpu_without_replay(tmp_path, monkeypatch, fault):
    with _guest(tmp_path, "40 43 90 ebfe") as d:
        send = d.probe.step
        called = []

        def changed(count, **params):
            called.append(count)
            result = send(count, **params)
            if fault == "registers":
                result[fault] = dict(result[fault], eax="ffffffff")
            elif fault == "cs_ip":
                result[fault] = "0000:0100"
            else:
                result[fault] += 1
            return result

        monkeypatch.setattr(d.probe, "step", changed)
        with pytest.raises(RustDOSProbeError, match="Counted step"):
            d.step(count=2)
        assert called == [2] and d.closed
