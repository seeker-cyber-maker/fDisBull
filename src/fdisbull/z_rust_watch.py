"""Same-owner, paused Rust-DOS original near-call watches."""

from copy import deepcopy

from .memory_search_runtime import _locked
from .z_call_contract import _identity
from .z_rust_near import _retain_stop, eligible
from .z_rust_pause import observe
from .z_rust_points import _check_overlap, _inventory, arm_points, cleanup_points
from .z_rust_requests import validate_watch


_KEY = "native_capture_watch"
_FORMAT = "fdisbull-native-capture-watch-1"
_INACTIVE = ("finished", "cancelled", "arm_failed")


def _preflight(ctx, name, options):
    if ctx.state.get("native_call_pending") or ctx.state.get("native_contract_pending"):
        raise ValueError("A previous native invocation needs recovery")
    if name in ctx.state.get("native_call_contracts", {}) and not options.get("replace"):
        raise ValueError("Capture already exists, use replace=true for another observation")


def _owned(session, watch):
    """Check every registration before allowing finish to consume any of them."""
    points = watch["breakpoints"]
    if [p["callsite"] for p in points] != [c["callsite"] for c in watch["candidates"]]:
        return False
    registry = _inventory(session)
    for record in points:
        key = record["breakpoint_id"]
        token = getattr(session, "_z_point_owners", {}).get(id(record))
        if not token:
            return False
        original, batch, run, probe, spec, addr, identifier = token
        if (record is not original or batch is not points or run != session.run_id
                or probe is not session.probe or spec is not registry.get(key)
                or key != identifier or addr != record["callsite"] or key in getattr(session, "_hooks", {})):
            return False
    return True


def _snapshot(ctx, watch):
    if watch is None:
        return dict(format=_FORMAT, phase="absent", active=False, candidate_hit=False, breakpoints=[]), None
    result = {k: deepcopy(v) for k, v in watch.items() if k not in ("capture_options", "runtime")}
    result.update(active=watch["phase"] not in _INACTIVE, candidate_hit=False,
                  runtime_matches=watch["runtime"] == _identity(ctx))
    if not result["runtime_matches"]:
        result["reason"] = "Watch belongs to another live owner"
        return result, None
    if watch["phase"] != "armed":
        return result, None
    try:
        snap = observe(ctx.d, watch["code_selector"])
        valid = _owned(ctx.d, watch)
    except (ValueError, TimeoutError, OSError) as error:
        result["reason"] = f"Cannot verify paused watch. {error}"
        return result, None
    status, ip = snap["status"], snap["ip"]
    stop = status.get("stop") or {}
    reason = stop.get("reason")
    point = next((p for p in watch["breakpoints"] if p["callsite"] == ip), None)
    result["current"] = dict(cpu_mode=snap["cpu_mode"], cs=snap["segments"]["cs"],
                             ip=ip, state="paused", stop=deepcopy(stop))
    result["at_candidate"] = point is not None
    # A previous landing accepted by near-call qualification cannot
    # substitute for a hit on this watch's own breakpoint.
    if reason == "breakpoint":
        accepted = ("sample" not in stop and point is not None
                    and stop.get("breakpoint") == point["breakpoint_id"])
    else:
        accepted = bool(reason) and stop.get("breakpoint") is None and eligible(ctx.d, snap)
    if not valid:
        result["reason"] = "Watch breakpoint ownership changed"
    elif status.get("hook_hits") or not accepted:
        result["reason"] = "Foreign debugger stop retained"
    elif reason == "breakpoint" and snap.get("state_seq") != snap.get("stop_seq"):
        # A paused edit preserves the hit address and breakpoint ID.
        # Refuse both finish modes before cleanup or capture publication.
        result["reason"] = (
            "State changed after the watch breakpoint. Cancel the watch and rearm at a fresh pause."
        )
    elif point:
        result.update(candidate_hit=True, hit_callsite=ip)
    return result, snap


def _failed_cleanup(watch, error):
    watch["phase"] = "cleanup_failed"
    watch["cleanup_errors"] = [dict(breakpoint_id=p["breakpoint_id"], error=str(error))
                               for p in watch["breakpoints"]]


def _cleanup(ctx, watch):
    if watch["phase"] == "cleanup_failed":
        pending = [row["breakpoint_id"] for row in watch.get("cleanup_errors", ())]
        if pending != [p["breakpoint_id"] for p in watch["breakpoints"]]:
            raise RuntimeError("Cannot verify cleanup of missing watch records")
    try:
        cleanup_points(ctx.d, watch["breakpoints"])
        if watch["breakpoints"]:
            raise RuntimeError("Unresolved watch breakpoints after cleanup")
    except Exception as error:
        _failed_cleanup(watch, error)
        raise
    watch["cleanup_errors"] = []


def _arm(ctx, name, callsites, selector, options):
    from .z_rust_near import candidate, qualify

    _preflight(ctx, name, options)
    if any(addr >= 0x100000 for addr in callsites) and not getattr(ctx.d, "native_extensions", False):
        raise ValueError("Extended-RAM points require an opted-in Rust-DOS session")
    session = ctx.d
    _check_overlap(session, _inventory(session), callsites)
    runtime = _identity(ctx)
    budget = options.pop("qualification_guest_ms", 1000)
    snap, used = qualify(session, selector, budget, options.get("timeout_ms", 10000))
    # qualify admits only benign or verified previous stops and its own timer.
    candidates = [candidate(session, snap, addr) for addr in callsites]
    if session is not ctx.d or runtime != _identity(ctx):
        raise ValueError("Watch owner changed during qualification")
    watch = dict(format=_FORMAT, name=name, runtime=runtime, code_selector=selector,
                 candidates=candidates, breakpoints=[], capture_options=deepcopy(options),
                 qualification_guest_ms=used, phase="arming",
                 scope="Original callsite event watch. No scene or argument semantics inferred.")
    ctx.state[_KEY] = watch
    try:
        arm_points(session, callsites, watch["breakpoints"])
    except Exception as error:
        watch.update(phase="arm_failed", error=f"{type(error).__name__}: {error}")
        if watch["breakpoints"]:
            # arm_points already attempted rollback. Do not dispatch it again.
            _failed_cleanup(watch, error)
        raise
    watch["phase"] = "armed"
    return _snapshot(ctx, watch)[0]


def _finish(ctx, watch, overrides):
    from .z_rust_near import candidate, owned_stop

    if watch["phase"] != "armed":
        raise ValueError("Watch cannot finish in this phase, inspect status before cancellation")
    options = {**watch["capture_options"], **overrides}
    validate_watch(getattr(ctx, "root", None), "finish", **options)
    _preflight(ctx, watch["name"], options)
    observed, snap = _snapshot(ctx, watch)
    if not observed["candidate_hit"]:
        raise RuntimeError(observed.get("reason", "No candidate stopped, watch retained"))
    addr = observed["hit_callsite"]
    row = next(c for c in watch["candidates"] if c["callsite"] == addr)
    if candidate(ctx.d, snap, addr) != row:
        raise RuntimeError("Original call bytes or callee signature changed, watch retained")
    session, probe = ctx.d, ctx.d.probe
    _cleanup(ctx, watch)
    watch.update(phase="finishing", hit_callsite=addr)
    try:
        with owned_stop(ctx.d, snap):
            result = ctx.capture_native_call(watch["name"], addr, watch["code_selector"], **options)
        if (options.get("execute") is False and result.get("status") == "inputs_observed"
                and snap["status"]["stop"]["reason"] == "breakpoint"):
            # Unlike an executed capture, a peek remains at the disarmed
            # watch point. Transfer only the exact pause that we inspected.
            from .rust_dos_deterministic import require_same_draw_stop
            current = observe(session, watch["code_selector"], expected_ip=addr)
            require_same_draw_stop(snap["status"], current["status"], "watch inspection")
            if (ctx.d is not session or session.probe is not probe or watch["runtime"] != _identity(ctx)
                    or current["state_seq"] != current["stop_seq"]):
                raise RuntimeError("Watch inspection lost its original pause")
            _retain_stop(session, current["status"])
        watch.update(phase="finished", capture_path=result.get("path"), capture_status=result.get("status"))
        return dict(watch=_snapshot(ctx, watch)[0], capture=result)
    except Exception as error:
        watch.update(phase="finish_failed", error=f"{type(error).__name__}: {error}")
        raise


def native_capture_watch(ctx, op="status", name=None, callsites=None, code_selector=None, **capture_options):
    """Arm flat32 E8 candidates, inspect, finish one observed call, or cancel."""
    validate_watch(getattr(ctx, "root", None), op, name, callsites, code_selector, **capture_options)
    return _dispatch(ctx.d, ctx, op, name, callsites, code_selector, capture_options)


@_locked
def _dispatch(session, ctx, op, name, callsites, selector, options):
    watch = ctx.state.get(_KEY)
    if op == "status":
        return _snapshot(ctx, watch)[0]
    if op == "arm":
        if watch and watch["phase"] not in _INACTIVE:
            raise ValueError("A capture watch is already active")
        return _arm(ctx, name, callsites, selector, options)
    if watch is None:
        raise ValueError("No capture watch exists")
    if watch["runtime"] != _identity(ctx):
        raise ValueError("Watch belongs to another live owner")
    if op == "cancel":
        _cleanup(ctx, watch)
        watch["phase"] = "cancelled"
        return _snapshot(ctx, watch)[0]
    return _finish(ctx, watch, options)
