"""Offline script and mixed operator stop routing, using stock-shaped replies."""
import pytest

from fdisbull.debug_script import execute_script, validate_script
from fdisbull.rust_dos_backend import RustDOSSession


WATCH = "wp:10140"
POINT = "10105"


class StoppedProbe:
    """One native write stop at the next execution point, then a normal step."""
    count = 0

    def registers(self):
        return dict(cs="1000", eip="00000105", cr0="00000010", state_seq=2, stop_seq=2,
                    system=dict(segments=dict(cs=dict(base="00010000", limit="0000FFFF"))))

    def status(self, **options):
        seq = 1 + self.count
        fields = dict(icount=self.count, cs_ip="1000:0105" if self.count == 1 else "1000:0106")
        stop = dict(fields, reason="step", seq=seq, op=seq, registers={})
        if self.count == 1:
            stop.update(reason="watchpoint", watch=dict(addr=WATCH[3:], len=1))
        return dict(fields, paused=True, cpu_mode="real", program="TEST.COM",
                    stop=stop, state_seq=seq, stop_seq=seq)

    def step(self, count, *, timeout, if_state_seq):
        assert count == 1 and if_state_seq == self.count + 1
        self.count += 1
        status = self.status()
        return {**status["stop"], "paused": True, "state_seq": status["state_seq"], "stop_seq": status["stop_seq"]}


def _session(hook, *, with_point=True):
    d = object.__new__(RustDOSSession)
    d.closed = False
    d.probe = StoppedProbe()
    d.run_id = "offline"
    d.version = {"id": 1}
    d._artifact = lambda name, kind, data, metadata: {"artifact": name}
    d.deterministic = True
    d.metadata = dict(capabilities={}, verified_entry_bytes=1)
    d._layer_setup()
    d._experiment_breakpoints = {WATCH: dict(access="w", length=1)}
    if with_point:
        d._experiment_breakpoints[POINT] = dict(access="x", length=1)
    if hook:
        d._hooks[hook] = dict(hook="log", hits=0, max_hits=3, once=False, breakpoints=[hook],
                              actions=[dict(op="layers", layers=[])])
        d.layers = lambda active: {"active": active}
    return d


def _route(*steps):
    return {"format": "fdisbull-script-1", "backend": "rust-dos", "steps": list(steps)}


@pytest.mark.parametrize("hook", [POINT, WATCH])
def test_expected_hook_does_not_release_an_independent_operator_stop(hook):
    d = _session(hook)
    result = execute_script(d, _route({"op": "step", "expect": "hook"}, {"op": "step"}))
    first = result["steps"][0]["result"]
    assert first["completed"] and first["outcome"] == "hook" and len(first["hook_hits"]) == 1
    assert first["stop_reason"]["breakpoint_ids"] == [WATCH, POINT]
    assert d.probe.count == 1
    assert first["coincident_operator_stop"] is True
    assert not result["ok"] and result["error"]["index"] == 1
    assert "operator" in result["error"]["message"]


def test_expected_hook_without_operator_can_continue():
    d = _session(WATCH, with_point=False)
    result = execute_script(d, _route({"op": "step", "expect": "hook"}, {"op": "step"}))
    assert result["ok"] and d.probe.count == 2


def test_expected_watch_without_hook_can_continue():
    d = _session(None, with_point=False)
    result = execute_script(d, _route({"op": "step", "expect": "watchpoint"}, {"op": "step"}))
    assert result["ok"] and d.probe.count == 2


def test_status_remains_available_but_does_not_release_operator_stop():
    d = _session(None)
    result = execute_script(d, _route({"op": "step"}, {"op": "status"}, {"op": "step"}))
    assert d.probe.count == 1
    assert result["steps"][1]["ok"] and result["steps"][1]["result"]["paused"]
    assert not result["ok"] and result["error"]["index"] == 2


@pytest.mark.parametrize("backend", ["wine-ne", "wine-qemu", "qemu-machine", "scummvm-agi", "scummvm-gob", "scummvm-kyra"])
def test_non_dos_step_grammar_is_unchanged(backend):
    script = dict(_route({"op": "step"}), backend=backend)
    assert validate_script(script) == script["steps"]
    with pytest.raises(ValueError, match="expect"):
        validate_script(dict(script, steps=[{"op": "step", "expect": "hook"}]))
