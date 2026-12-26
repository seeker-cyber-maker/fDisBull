"""A 409 alone does not prove a request stopped before acquiring the caller."""

from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from fdisbull import z_rust_invoke
from fdisbull.rust_dos_probe import (
    RustDOSEditConflict, RustDOSNearRefusal, RustDOSProbe, RustDOSProbeError, _near_conflict,
)
from test_z_rust_near_requests import owner  # noqa: F401  reusable headless controller


INSTANCE = "fa0123456789bcde"
PAYLOAD = dict(action=dict(op="replay"), instance=INSTANCE)
REFUSAL = dict(req=104, instance=INSTANCE, state_seq=9, stop_seq=6, action="replay",
               precondition="near_frame", started=False, error="expired or unknown original caller")


def check(row, *, seq="9", req="104"):
    return _near_conflict(PAYLOAD, 9, seq, req, json.dumps(row).encode())


def test_refusal_needs_the_original_frame_feature():
    probe = RustDOSProbe.__new__(RustDOSProbe)
    features = ["ops", "if_state_seq", "near_refusal_v1"]
    probe._json_request = lambda *a, **kw: dict(name="rust-dos", api_version=1, features=features, instance=INSTANCE)
    with pytest.raises(RustDOSProbeError, match="no supported native extensions"):
        probe.negotiate_native(timeout=1)
    assert not probe.native_features
    features.append("near_frame_v1")
    assert probe.negotiate_native(timeout=1) == frozenset({"near_frame_v1", "near_refusal_v1"})


def test_only_a_matching_unambiguous_reply_can_prove_refusal():
    assert isinstance(check(REFUSAL), RustDOSNearRefusal)
    for field in REFUSAL:
        row = dict(REFUSAL)
        del row[field]
        assert type(check(row)) is RustDOSEditConflict
    for seq, req in (("8", "104"), ("9", "105"), (None, "104"), ("9", None)):
        assert type(check(REFUSAL, seq=seq, req=req)) is RustDOSEditConflict
    for raw in (b"invalid", b"[]", b"{}", b'{"started":true,' + json.dumps(REFUSAL).encode()[1:]):
        assert type(_near_conflict(PAYLOAD, 9, "9", "104", raw)) is RustDOSEditConflict


@pytest.mark.parametrize("bad", [
    dict(instance="0123456789abcdef"), dict(instance=1), dict(action="invoke"), dict(action="restore"),
    dict(req=True), dict(stop_seq=False), dict(stop_seq=-1), dict(state_seq=8), dict(state_seq=9.0),
    dict(started=0), dict(started=True), dict(started=None), dict(op=104), dict(seq=4), dict(error=""),
    dict(error=None), dict(precondition="state_seq"),
])
def test_foreign_or_ambiguous_refusal_is_not_an_acknowledgement(bad):
    assert type(check({**REFUSAL, **bad})) is RustDOSEditConflict


@pytest.mark.parametrize("difference", [
    None, "stop_seq", "icount", "instance", "registers", "clock", "active", "memory", "reply", "lost",
])
def test_only_an_unchanged_caller_can_release_the_hold(monkeypatch, difference):
    before = dict(status=dict(instance=INSTANCE, stop={"reason": "load"}, activity=dict(emulated_ns=99), op=None),
                  ip=0x1100, esp=0x4800, state_seq=9, stop_seq=6, icount=8, segments={"cs": 8},
                  flags=2, general={"eax": 3}, run="current", stop=dict(program="TALLY.COM"),
                  raw=dict(system=dict(segments=dict(cs=1, ss=2))))
    after = deepcopy(before)
    refusal = check(REFUSAL)
    if difference in ("stop_seq", "icount"):
        after[difference] += 1
    elif difference == "instance":
        after["status"]["instance"] = "0123456789abcdef"
    elif difference == "clock":
        after["status"]["activity"]["emulated_ns"] += 1
    elif difference == "registers":
        after["general"]["eax"] += 1
    elif difference == "active":
        after["status"]["op"] = 1
    elif difference == "reply":
        refusal = check(dict(REFUSAL, stop_seq=7))
    elif difference == "lost":
        refusal = TimeoutError("lost")
    calls = []

    def control(*args, **kwargs):
        calls.append(args[3])
        raise refusal

    monkeypatch.setattr(z_rust_invoke, "_control", control)
    monkeypatch.setattr(z_rust_invoke, "observe", lambda *a, **k: after)
    monkeypatch.setattr(z_rust_invoke, "read_at", lambda *a, **k: b"X" if difference == "memory" else b"Z")
    ctx = SimpleNamespace(d=object(), state={})
    pending = dict(phase="requesting")
    with pytest.raises((RustDOSNearRefusal, RuntimeError, TimeoutError)):
        z_rust_invoke._begin(ctx, "pending", pending, before, 100, "replay", [(0x1234, b"Z", "stack")])
    assert calls == ["replay"]
    if difference:
        assert ctx.state["pending"] is pending
    else:
        assert not ctx.state


@pytest.mark.parametrize("phase", ["armed", "arming", "finishing", "finish_failed", "cleanup_failed"])
def test_restore_preserves_unresolved_watch_on_direct_and_planned_routes(owner, phase):
    ctx = owner.ctx
    state = dict(phase=phase, name="paused", breakpoints=[])
    ctx.state["native_capture_watch"] = state
    ctx._session_slots["prior"] = (ctx.d, dict(backend="rust-dos", run=ctx.d.run_id, artifact="slot", sha256="a" * 64))
    with pytest.raises(ValueError, match="Cancel"):
        ctx.session_restore("prior")
    with pytest.raises(ValueError, match="Cancel"):
        owner._check_session_plan([dict(verb="session-restore", params=dict(slot="prior"))])
    assert ctx.state["native_capture_watch"] is state and not ctx.d.calls
