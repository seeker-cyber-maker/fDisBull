"""Continue an inspected owned stop without running past the original call."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from fdisbull.z_rust_near import eligible
from test_z_rust_near_live import (
    PROGRAMS, _launched, capture, check, clock, cpu, elapsed, ok, opened, refuse,
)


WATCH = "native-capture-watch"


@pytest.mark.parametrize("profile", ["fixed", "ordinary", "dosbox"])
def test_watched_inputs_then_capture_the_same_call(tmp_path, profile):
    with opened(tmp_path, "orbit", profile) as (z, base):
        site = base + 48
        options = dict(code_selector=8, argument_registers=["eax", "edi"],
                       guest_ms=200, timeout_ms=45000)
        armed = ok(z, WATCH, op="arm", name="peek", callsites=[site, base + 54], **options)
        assert len(armed["breakpoints"]) == 2
        ok(z, "run", guest_ms=80, fast_forward=False, stop_on_hook=True)
        hit = ok(z, WATCH, op="status")
        assert hit["candidate_hit"] and hit["hit_callsite"] == site
        if profile != "dosbox":
            assert clock(z)["stop"]["reason"] == "breakpoint"
        before = cpu(z)
        with elapsed(z, profile, 0):
            finished = ok(z, WATCH, op="finish", execute=False)
        assert finished["watch"]["phase"] == "finished" and not finished["watch"]["breakpoints"]
        peek = finished["capture"]
        assert peek["status"] == "inputs_observed" and peek["callsite"] == site
        assert [row["value"] for row in peek["arguments"]] == [3, base + 128]
        assert cpu(z) == before
        check(z, "orbit", base, 48, 3, 0, 0)
        if profile != "dosbox":
            assert not z.ctx.d._native_control_ids()
        with elapsed(z, profile, 5):
            result = ok(z, "capture-native-call", name="award", callsite=site, **options)
        capture(result, profile, site, base + 80, 3, 5)
        check(z, "orbit", base, 53, 3, 3, 3)
        if profile != "dosbox":
            assert not z.ctx.d._native_control_ids()


@pytest.mark.parametrize("profile", ["fixed", "ordinary"])
def test_protected_sample_then_watch_and_invoke(tmp_path, monkeypatch, profile):
    # Stop Tally at a two-byte self-loop after entering flat32. Both clocks
    # can now land on the same caller regardless of the host batch length.
    image = bytearray(PROGRAMS["tally"])
    assert image[96:98] == b"\xeb\x4e"
    image[96:98] = b"\xeb\xfe"
    monkeypatch.setitem(PROGRAMS, "still", bytes(image))
    with _launched(tmp_path, "still", profile) as z:
        d = z.ctx.d
        if not d._native_feature("near_frame_v1"):
            pytest.skip("this build does not negotiate the assisted near-call frame")
        base = d.runtime_base
        result = ok(z, "sample-contexts", probes=1, guest_ms=10, timeout_ms=30000)
        assert result["status"] == "sampled" and result["completed_probes"] == 1
        sample = clock(z)
        assert sample["stop"]["reason"] == ("sample_time" if profile == "ordinary" else "time")
        assert sample["state_seq"] == sample["stop_seq"] == result["observations"][-1]["stop_seq"]
        check(z, "still", base, 96, 3, 0, 0)
        arm = dict(op="arm", name="idle", callsites=[base + 176],
                   code_selector=8, qualification_guest_ms=0)
        invoke = dict(entry=base + 208, boundary=base + 96, code_selector=8,
                      args={"eax": 7}, expected_hex=image[208:224].hex())
        if profile == "ordinary" and not d._native_feature("near_sample_v1"):
            # The old fork must not receive a speculative frame request.
            def unexpected(*args, **kwargs):
                pytest.fail("dispatched a native control without near_sample_v1")

            with monkeypatch.context() as guard:
                guard.setattr(d.probe, "native_control", unexpected)
                refuse(z, base, "near_sample_v1", WATCH, **arm)
                refuse(z, base, "near_sample_v1", "invoke-native", **invoke)
            assert "native_capture_watch" not in z.ctx.state
            return
        before = cpu(z)
        with elapsed(z, profile, 0):
            watch = ok(z, WATCH, **arm)
            assert watch["phase"] == "armed" and not watch["candidate_hit"]
            cancelled = ok(z, WATCH, op="cancel")
            assert cancelled["phase"] == "cancelled" and not cancelled["breakpoints"]
        assert not d._native_control_ids()
        with elapsed(z, profile, 4):
            award = ok(z, "invoke-native", **invoke)
        assert int(award["returned_eax"], 16) == 7
        assert award["registers_restored"] and award["stack_restored"] and cpu(z) == before
        check(z, "still", base, 96, 3, 7, 7)


def test_an_unowned_sample_does_not_admit_a_near_call():
    session = SimpleNamespace(run_id="run", probe=object(), deterministic=False)
    snap = dict(run="run", state_seq=7, stop_seq=7, icount=11, ip=0x1000,
                stop=dict(program="STILL.COM"),
                status=dict(instance="0123456789abcdef", stop=dict(reason="sample_time")))
    assert not eligible(session, snap)


@pytest.mark.parametrize("missing", [
    "ordinary_sample_v1", "near_frame_v1", "near_sample_v1", None,
])
def test_near_sample_negotiation_requires_both_operations_and_explicit_token(missing):
    from fdisbull.rust_dos_probe import RustDOSProbe

    probe = RustDOSProbe.__new__(RustDOSProbe)
    features = ["ops", "if_state_seq", "near_frame_v1", "ordinary_sample_v1", "near_sample_v1"]
    if missing:
        features.remove(missing)
    version = dict(name="rust-dos", api_version=1, features=features, instance="0123456789abcdef")
    probe._json_request = lambda *args, **kwargs: version
    offered = probe.negotiate_native(timeout=1)
    assert ("near_sample_v1" in offered) is (missing is None)
    assert offered - {"near_sample_v1"} == {"ordinary_sample_v1", "near_frame_v1"} - {missing}


def _sampled(*, legacy=False):
    # Use the existing local journal double, with a protected landing.
    from test_z_rust_dos_contexts import Ordinary
    from fdisbull.z_rust_samples import sample_contexts

    session = Ordinary()
    session.probe.native_features |= {"near_frame_v1"}
    if not legacy:
        session.probe.native_features |= {"near_sample_v1"}

    def protected(ack, report, live):
        live["cpu_mode"] = "protected"
        live["cs_ip"] = "0008:00010112"
        stop = live["stop"]
        stop["cs_ip"] = live["cs_ip"]
        stop["registers"].update(cs="0008", eip="00010112")
        stop["registers"]["system"].update(mode="protected", code32=True)
        report.update(stop=deepcopy(stop), end=deepcopy(stop))

    session.changed = protected
    result = sample_contexts(session, probes=1)
    assert result["status"] == "sampled", result
    status = session.current
    snap = dict(run=session.run_id, status=status, stop=dict(program=status["program"]),
                state_seq=status["state_seq"], stop_seq=status["stop_seq"], icount=status["icount"],
                ip=0x10112, segments=dict(cs=8))
    assert eligible(session, snap) is not legacy
    return session, snap


def test_old_fork_samples_without_granting_near_call_authority():
    from fdisbull.z_rust_near import _seek, qualify

    session, snap = _sampled(legacy=True)
    session._raw_status = lambda: deepcopy(snap["status"])
    before = list(session.history)
    with pytest.raises(ValueError, match="near_sample_v1"):
        qualify(session, 8, 0, 1000)
    with pytest.raises(ValueError, match="near_sample_v1"):
        _seek(session, 8, snap["ip"], 1, 0)
    assert session.history == before and not hasattr(session, "_z_near_continuation")


@pytest.mark.parametrize("change", [
    "owner", "probe", "instance", "run", "program", "edit", "stop", "operation",
    "hook", "ip", "elapsed", "cause", "register", "closed", "clock",
])
def test_only_the_confirmed_sample_can_continue(change):
    from copy import copy

    session, snap = _sampled()
    status = snap["status"]
    if change == "owner":
        session = copy(session)
    elif change == "probe":
        session.probe = copy(session.probe)
    elif change == "instance":
        session.probe.native_instance = status["instance"] = "1111111111111111"
    elif change == "run":
        session.run_id = snap["run"] = "other"
    elif change == "program":
        status["program"] = snap["stop"]["program"] = "OTHER.COM"
    elif change == "edit":
        status["state_seq"] = snap["state_seq"] = status["state_seq"] + 1
    elif change == "stop":
        status["stop_seq"] = snap["stop_seq"] = status["stop_seq"] + 1
    elif change == "operation":
        status["op"] = 50
    elif change == "hook":
        status["hook_hits"] = ["foreign"]
    elif change == "ip":
        snap["ip"] += 1
    elif change == "elapsed":
        status["activity"]["emulated_ns"] += 1
    elif change == "cause":
        status["stop"]["cause"] += 1
    elif change == "register":
        status["stop"]["registers"]["esp"] = "00009000"
    elif change == "closed":
        session.closed = True
    elif change == "clock":
        session.deterministic = True
    assert not eligible(session, snap)
    assert len(session.advances) == 1


@pytest.mark.parametrize("failure", ["cleanup", "capture", "changed", None])
def test_only_a_finished_unchanged_inspection_preserves_the_breakpoint(monkeypatch, failure):
    from fdisbull import z_rust_near, z_rust_watch
    from fdisbull.z_call_contract import _identity

    session, snap = _sampled()
    site = snap["ip"]
    snap["status"]["stop"].pop("sample")
    snap["status"]["stop"].update(reason="breakpoint", breakpoint="10112")
    assert not eligible(session, snap)
    current = deepcopy(snap)
    candidate = dict(callsite=site)
    hit = dict(candidate_hit=True, hit_callsite=site)
    ctx = SimpleNamespace(d=session, state={})
    watch = dict(phase="armed", name="peek", runtime=_identity(ctx), code_selector=8,
                 candidates=[candidate], capture_options=dict(execute=False),
                 breakpoints=[dict(callsite=site, breakpoint_id="10112")])

    def cleanup(session, points):
        if failure == "cleanup":
            raise RuntimeError("cleanup failed")
        points.clear()

    def capture_inputs(*args, **kwargs):
        assert not watch["breakpoints"] and eligible(session, snap)
        if failure == "capture":
            raise RuntimeError("capture failed")
        if failure == "changed":
            current["status"]["state_seq"] += 1
        return dict(status="inputs_observed", path="peek.json")

    ctx.capture_native_call = capture_inputs
    monkeypatch.setattr(z_rust_watch, "_snapshot", lambda *args: (hit, snap))
    monkeypatch.setattr(z_rust_watch, "cleanup_points", cleanup)
    monkeypatch.setattr(z_rust_watch, "observe", lambda *args, **kwargs: current)
    monkeypatch.setattr(z_rust_near, "candidate", lambda *args: candidate)
    if failure:
        with pytest.raises((RuntimeError, ValueError), match="cleanup|capture|changed"):
            z_rust_watch._finish(ctx, watch, {})
        assert not eligible(session, snap)
    else:
        z_rust_watch._finish(ctx, watch, {})
        assert eligible(session, snap)
        snap["status"]["stop"]["breakpoint"] = "foreign"
        assert not eligible(session, snap)


def test_interrupted_sample_cannot_be_reclassified_as_a_normal_pause():
    session, snap = _sampled()
    snap["status"]["stop"]["reason"] = "request"
    assert not eligible(session, snap)
