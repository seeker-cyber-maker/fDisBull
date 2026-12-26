"""Exercise real point ownership and watch lifecycle with an inert CPU."""

from contextlib import contextmanager
from copy import deepcopy
import json
import sys
from types import SimpleNamespace

import pytest

from fdisbull import z_rust_watch
from fdisbull.z_rust_watch import native_capture_watch as watch


class Session:
    backend_name = "rust-dos"
    closed = False
    run_id = "owner"
    ip = 3
    signature = "aa" * 16
    fail_delete = fail_capture = False

    def __init__(self):
        self.stop = {"reason": "pause"}
        self.metadata = {"capabilities": {"breakpoints": True}}
        self.probe = object()
        self._experiment_breakpoints = {}
        self.events = []

    def _require_native_execution(self):
        pass

    def _native_control_ids(self):
        return set(self._experiment_breakpoints)

    @staticmethod
    def _runtime_linear(key):
        return int(key, 16)

    def breakpoint(self, address):
        key = f"{address['offset']:05X}"
        self.events.append(("add", key))
        self._experiment_breakpoints[key] = dict(address=address, access="x", length=1)
        return dict(run=self.run_id, backend=self.backend_name, breakpoint_id=key)

    def delete_breakpoint(self, key):
        self.events.append(("delete", key))
        if self.fail_delete:
            raise TimeoutError("unknown delete")
        del self._experiment_breakpoints[key]
        return dict(run=self.run_id, backend=self.backend_name, deleted=key)


def observe(session, selector):
    return dict(cpu_mode="protected", ip=session.ip, segments={"cs": selector},
                status={"stop": session.stop, "hook_hits": getattr(session, "hook_hits", [])})


def qualify(session, selector, guest_ms, timeout_ms):
    session.events.append(("qualify", guest_ms, timeout_ms))
    return observe(session, selector), 0


def candidate(session, snapshot, addr):
    return dict(callsite=addr, entry=addr + 5, call_hex="e800000000", signature_hex=session.signature)


@contextmanager
def owned_stop(session, snapshot):
    assert not session._experiment_breakpoints
    session.events.append(("admit", snapshot["ip"]))
    yield


@pytest.fixture
def ctx(monkeypatch):
    monkeypatch.setitem(sys.modules, "fdisbull.z_rust_near",
                        SimpleNamespace(candidate=candidate, qualify=qualify, owned_stop=owned_stop))
    monkeypatch.setattr(z_rust_watch, "observe", observe)
    session = Session()

    def capture(name, addr, selector, **options):
        session.events.append(("capture", name, addr, selector, options))
        if session.fail_capture:
            raise RuntimeError("capture failed")
        return dict(path="evidence.json", status="complete")

    return SimpleNamespace(d=session, state={}, capture_native_call=capture)


def arm(ctx, **options):
    return watch(ctx, "arm", "probe", [10, 20], 8, **options)


def hit(ctx):
    ctx.d.ip = 20
    ctx.d.stop = {"reason": "breakpoint", "breakpoint": "00014"}


def test_arm_status_finish(ctx):
    assert watch(ctx)["phase"] == "absent"
    armed = arm(ctx, argument_bytes=10)
    assert not armed["candidate_hit"] and armed["active"]
    assert ctx.d.events[0] == ("qualify", 1000, 10000)
    armed["breakpoints"].clear()
    hit(ctx)
    status = watch(ctx)
    assert status["candidate_hit"] and status["hit_callsite"] == 20
    assert len(status["breakpoints"]) == 2 and "runtime" not in status
    result = watch(ctx, "finish", guest_ms=12)
    assert result["watch"]["phase"] == "finished" and not result["watch"]["active"]
    assert result["watch"]["capture_path"] == result["capture"]["path"]
    assert ctx.d.events[-4:] == [("delete", "00014"), ("delete", "0000A"),
                                 ("admit", 20), ("capture", "probe", 20, 8,
                                                  {"argument_bytes": 10, "guest_ms": 12})]
    json.dumps([result, status, ctx.state])


def test_no_effect_preflight(ctx):
    with pytest.raises(ValueError):
        arm(ctx, execute=False, continuation_steps=1)
    with pytest.raises(ValueError):
        watch(ctx, "arm", "probe", [10, 0x100000], 8)
    ctx.state["native_call_pending"] = {"recovery": True}
    with pytest.raises(ValueError):
        arm(ctx)
    assert not ctx.d.events


def test_merged_options_before_cleanup(ctx):
    arm(ctx, execute=False, qualification_guest_ms=0)
    assert ctx.d.events[0] == ("qualify", 0, 10000)
    hit(ctx)
    with pytest.raises(ValueError, match="continuation_steps"):
        watch(ctx, "finish", continuation_steps=1)
    ctx.state["native_call_contracts"] = {"probe": {}}
    with pytest.raises(ValueError, match="replace"):
        watch(ctx, "finish")
    assert len(watch(ctx)["breakpoints"]) == 2


@pytest.mark.parametrize("reason", ["time", "watchpoint", "exception", "breakpoint", "unknown"])
def test_foreign_stop_and_cancel(ctx, reason):
    arm(ctx)
    hit(ctx)
    ctx.d.stop = {"reason": reason, "breakpoint": "0000A"}
    assert not watch(ctx)["candidate_hit"]
    with pytest.raises(RuntimeError, match="Foreign"):
        watch(ctx, "finish")
    assert len(ctx.d._experiment_breakpoints) == 2
    assert watch(ctx, "cancel")["phase"] == "cancelled"
    assert not ctx.d._experiment_breakpoints
    assert not any(event[0] == "capture" for event in ctx.d.events)


def test_signature_change_and_recycled_id(ctx):
    arm(ctx)
    hit(ctx)
    ctx.d.signature = "bb" * 16
    with pytest.raises(RuntimeError, match="signature"):
        watch(ctx, "finish")
    points = ctx.d._experiment_breakpoints
    points["0000A"] = deepcopy(points["0000A"])
    with pytest.raises(RuntimeError, match="ownership"):
        watch(ctx, "finish")
    assert len(points) == 2 and watch(ctx)["phase"] == "armed"


def test_owner_change(ctx):
    arm(ctx)
    previous = ctx.d
    ctx.d = Session()
    assert not watch(ctx)["runtime_matches"]
    with pytest.raises(ValueError, match="owner"):
        watch(ctx, "cancel")
    assert len(previous._experiment_breakpoints) == 2 and not ctx.d.events


def test_cleanup_failure_is_visible(ctx):
    arm(ctx)
    hit(ctx)
    ctx.d.fail_delete = True
    with pytest.raises(RuntimeError, match="unknown delete"):
        watch(ctx, "finish")
    status = watch(ctx)
    assert status["phase"] == "cleanup_failed" and len(status["cleanup_errors"]) == 2
    before = list(ctx.d.events)
    with pytest.raises(RuntimeError, match="uncertain"):
        watch(ctx, "cancel")
    assert ctx.d.events == before


def test_never_repeat_failed_capture(ctx):
    arm(ctx)
    hit(ctx)
    ctx.d.fail_capture = True
    with pytest.raises(RuntimeError, match="capture failed"):
        watch(ctx, "finish")
    assert watch(ctx)["phase"] == "finish_failed"
    with pytest.raises(ValueError, match="phase"):
        watch(ctx, "finish")
    assert len([e for e in ctx.d.events if e[0] == "capture"]) == 1


@pytest.mark.parametrize("reason,used", [("time", 1), ("breakpoint", 0)])
def test_qualified_entry_is_not_automatically_a_watch_hit(ctx, monkeypatch, reason, used):
    ctx.d.ip = 20
    ctx.d.stop = {"reason": reason, "breakpoint": "00AAA"}
    near = sys.modules["fdisbull.z_rust_near"]
    monkeypatch.setattr(near, "qualify", lambda session, selector, *args: (observe(session, selector), used))
    armed = arm(ctx)
    assert armed["phase"] == "armed" and armed["qualification_guest_ms"] == used
    assert not armed["candidate_hit"]
    with pytest.raises(RuntimeError, match="Foreign"):
        watch(ctx, "finish")
    assert len(ctx.d._experiment_breakpoints) == 2


def test_qualification_refusal_leaves_no_points(ctx, monkeypatch):
    def refuse(*args):
        raise RuntimeError("foreign stop")

    monkeypatch.setattr(sys.modules["fdisbull.z_rust_near"], "qualify", refuse)
    with pytest.raises(RuntimeError, match="foreign stop"):
        arm(ctx)
    assert watch(ctx)["phase"] == "absent" and not ctx.d.events


def test_partial_arm_preserves_cleanup_failure(ctx, monkeypatch):
    add = ctx.d.breakpoint

    def fail_second(address):
        if address["offset"] == 20:
            raise TimeoutError("second insertion")
        return add(address)

    monkeypatch.setattr(ctx.d, "breakpoint", fail_second)
    ctx.d.fail_delete = True
    with pytest.raises(RuntimeError, match="cleanup"):
        arm(ctx)
    status = watch(ctx)
    assert status["phase"] == "cleanup_failed"
    assert status["breakpoints"] == [dict(callsite=10, breakpoint_id="0000A")]
    assert status["cleanup_errors"][0]["breakpoint_id"] == "0000A"
    assert ctx.d.events.count(("delete", "0000A")) == 1


def test_watch_report_is_checked_before_mutation_and_again_before_cleanup(ctx, tmp_path):
    ctx.root = tmp_path
    destination = tmp_path / "observed.json"
    destination.write_text("earlier report")
    with pytest.raises(ValueError, match="new evidence file"):
        arm(ctx, output=destination.name)
    with pytest.raises(ValueError, match="summary"):
        arm(ctx, summary=1)
    assert ctx.d.events == []

    arm(ctx, output="slot.json", summary=True)
    hit(ctx)
    (tmp_path / "slot.json").write_text("another observer")
    before = list(ctx.d.events)
    with pytest.raises(ValueError, match="new evidence file"):
        watch(ctx, "finish")
    with pytest.raises(ValueError, match="summary"):
        watch(ctx, "finish", summary="no")
    assert ctx.d.events == before
    assert watch(ctx)["candidate_hit"] and len(watch(ctx)["breakpoints"]) == 2
    assert watch(ctx, "finish", output="other.json", summary=False)["watch"]["phase"] == "finished"
    assert ctx.d.events[-1][-1] == dict(output="other.json", summary=False)
    assert destination.read_text() == "earlier report"
    assert (tmp_path / "slot.json").read_text() == "another observer"


@pytest.mark.parametrize("operation", ["cancel", "status"])
@pytest.mark.parametrize("option", [{"summary": False}, {"output": "later.json"}])
def test_watch_options_only_belong_to_arm_or_finish(ctx, operation, option):
    with pytest.raises(ValueError, match="unexpected option"):
        watch(ctx, operation, **option)
    assert not ctx.d.events


@pytest.mark.parametrize("reason", ["load", "time"])
def test_watch_can_finish_at_an_ordinary_qualified_pause(ctx, reason):
    ctx.d.ip = 20
    ctx.d.stop = {"reason": reason}
    armed = arm(ctx)
    assert armed["candidate_hit"] and armed["hit_callsite"] == 20
    assert watch(ctx)["current"]["stop"] == {"reason": reason}
    assert watch(ctx, "finish")["watch"]["phase"] == "finished"
    assert not ctx.d._experiment_breakpoints
    assert [event[:3] for event in ctx.d.events if event[0] == "capture"] == [("capture", "probe", 20)]


@pytest.mark.parametrize("reason", ["load", "time", "breakpoint"])
def test_hook_hit_preserves_the_paused_watch(ctx, reason):
    arm(ctx)
    hit(ctx)
    if reason != "breakpoint":
        ctx.d.stop = {"reason": reason}
    ctx.d.hook_hits = ["foreign"]
    before = list(ctx.d.events)
    assert not watch(ctx)["candidate_hit"]
    with pytest.raises(RuntimeError, match="Foreign"):
        watch(ctx, "finish")
    assert ctx.d.events == before
    assert len(ctx.d._experiment_breakpoints) == 2


@pytest.mark.parametrize("stop", [
    {"reason": "load", "breakpoint": "0000A"},
    {"reason": "time", "breakpoint": "00014"},
    {"reason": "breakpoint"}, {"reason": "watchpoint"}, {},
])
def test_inconsistent_stop_does_not_qualify(ctx, stop):
    arm(ctx)
    ctx.d.ip = 20
    ctx.d.stop = stop
    assert not watch(ctx)["candidate_hit"]
    with pytest.raises(RuntimeError, match="Foreign"):
        watch(ctx, "finish")
    assert len(ctx.d._experiment_breakpoints) == 2


def test_retained_cleanup_failure_cannot_be_reported_as_cancelled(ctx, monkeypatch):
    arm(ctx)
    ctx.d.fail_delete = True
    with pytest.raises(RuntimeError, match="unknown delete"):
        watch(ctx, "cancel")
    before = list(ctx.d.events)
    monkeypatch.setattr(z_rust_watch, "cleanup_points", lambda session, points: None)
    with pytest.raises(RuntimeError, match="Unresolved"):
        watch(ctx, "cancel")
    status = watch(ctx)
    assert status["phase"] == "cleanup_failed" and status["active"]
    assert len(status["breakpoints"]) == len(status["cleanup_errors"]) == 2
    with pytest.raises(ValueError, match="already active"):
        arm(ctx)
    assert ctx.d.events == before


@pytest.mark.parametrize("missing", [1, 2])
def test_missing_failed_cleanup_records_do_not_clear_pending_errors(ctx, missing):
    arm(ctx)
    ctx.d.fail_delete = True
    with pytest.raises(RuntimeError, match="unknown delete"):
        watch(ctx, "cancel")
    before = list(ctx.d.events)
    del ctx.state["native_capture_watch"]["breakpoints"][:missing]
    with pytest.raises(RuntimeError, match="missing watch records"):
        watch(ctx, "cancel")
    status = watch(ctx)
    assert status["phase"] == "cleanup_failed" and status["active"]
    assert len(status["cleanup_errors"]) == 2
    assert ctx.d.events == before
