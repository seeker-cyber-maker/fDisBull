"""Observe direct near calls on one owned, flat protected DOS guest.

Public controller records contain observations. Captured CPU and stack
frames for replay live only in the emulating process. The debugger never
imports a serialized CPU, creates a code stub or changes the program.
"""

import json
import time
from contextlib import contextmanager
from copy import deepcopy
from weakref import ref

from .debug_timeline import FrameTimelineSessionMixin
from .operation_budget import request_deadline
from .rust_dos_native_fetch import _same
from .rust_dos_ram import qualify as qualify_ram
from .z_call_contract import REGISTERS, _identity, _trigger_has_stop
from .z_rust_pause import observe, read_at
from .z_rust_points import arm_points, cleanup_points
from .z_rust_return import return_evidence
from .z_rust_watch_options import check_capture


FEATURE = "near_frame_v1"
NORMAL = ("program_start", "pause", "request", "step", "time", "load")
WINDOW = 4112


def supported(session):
    from .rust_dos_backend import RustDOSSession
    from .rust_dos_probe import _valid_instance

    probe = getattr(session, "probe", None)
    return (issubclass(type(session), RustDOSSession) and not getattr(session, "closed", True)
            and session._native_feature(FEATURE) and FEATURE in getattr(probe, "native_features", ())
            and _valid_instance(getattr(probe, "native_instance", None)))


def _left(deadline):
    ms = int((deadline - time.monotonic()) * 1000)
    if ms < 1:
        raise TimeoutError("Rust-DOS near call deadline expired")
    return min(600000, ms)


@contextmanager
def bounded(session, timeout_ms):
    """An entire operation shares one deadline, including nested reads."""
    if not supported(session):
        raise ValueError("Rust-DOS near calls require negotiated near_frame_v1")
    deadline = request_deadline(session, timeout_ms)
    previous = session.probe._request_deadline
    if previous is not None:
        deadline = min(previous, deadline)
    with FrameTimelineSessionMixin._timeline_gate(session), session.probe.request_budget(deadline):
        if any(getattr(session, k, None) for k in ("_access_points", "_overlay", "_hooks")):
            raise ValueError("Near calls require a guest without debugger substitutions or hooks")
        _left(deadline)
        yield deadline


def _pin(snapshot):
    return (snapshot["run"], snapshot["status"]["instance"], snapshot["stop"]["program"],
            snapshot["state_seq"], snapshot["stop_seq"], snapshot["icount"], snapshot["ip"],
            snapshot["status"]["stop"].get("breakpoint"))


@contextmanager
def owned_stop(session, snapshot):
    """Let a watch hand its verified, disarmed stop to the capture."""
    prior = getattr(session, "_z_near_watch_stop", None)
    session._z_near_watch_stop = _pin(snapshot)
    try:
        yield
    finally:
        session._z_near_watch_stop = prior


def _retain_stop(session, status):
    """Keep one verified pause in its live owner, never in a report or a recipe."""
    session._z_near_continuation = (
        ref(session), session.probe, session.run_id, status["instance"], status["program"],
        deepcopy(status["stop"]),
    )


def _retained(session, snapshot):
    saved = getattr(session, "_z_near_continuation", None)
    if saved is None:
        return False
    owner, probe, run, instance, program, stop = saved
    status = snapshot["status"]
    # Breakpoint registration and inspection can add journal entries.
    # Neither may change the guest or replace the original stop.
    if (owner() is not session or session.closed or session.probe is not probe
            or status.get("cpu_mode") != "protected" or not session._native_feature(FEATURE)
            or not session.run_id == snapshot["run"] == run
            or not probe.native_instance == status["instance"] == instance
            or not status["program"] == snapshot["stop"]["program"] == program
            or status.get("hook_hits") or status.get("op") is not None
            or status.get("paused") is not True or status.get("quiescent") is not True
            or not _same(status.get("input_queue"), 0)
            or not _same(status["stop"], stop)):
        return False
    sequences = (status["state_seq"], status["stop_seq"], snapshot["state_seq"], snapshot["stop_seq"])
    return (all(_same(value, stop["seq"]) for value in sequences)
            and _same(snapshot["icount"], stop["icount"])
            and _same(status["icount"], stop["icount"])
            and _same(status["activity"]["emulated_ns"], stop["emu_ns"])
            and status["cs_ip"] == stop["cs_ip"]
            and snapshot["ip"] == int(stop["registers"]["eip"], 16)
            and snapshot["segments"]["cs"] == int(stop["registers"]["cs"], 16))


def _ordinary_stop(stop):
    # A manual stop that interrupted sampling is not a completed interval.
    return stop["reason"] in NORMAL and "sample" not in stop


def supports_sample_continuation(session):
    features = ("ordinary_sample_v1", FEATURE, "near_sample_v1")
    return (session.deterministic is False and all(
        session._native_feature(key) and key in session.probe.native_features for key in features))


def _check_sample_support(session, status):
    # Older forks expose both operations separately but refuse a near frame
    # at a sample stop. Refuse locally before borrowing the caller.
    stop = status.get("stop") or {}
    if stop.get("reason") == "sample_time" and not supports_sample_continuation(session):
        raise ValueError("Continuing an ordinary sample requires negotiated near_sample_v1")


def eligible(session, snapshot):
    stop = snapshot["status"]["stop"]
    if stop["reason"] == "sample_time":
        return (_retained(session, snapshot) and supports_sample_continuation(session)
                and snapshot["status"].get("deterministic", False) is None)
    if stop["reason"] == "breakpoint" and "sample" not in stop:
        owned = (getattr(session, "_z_near_watch_stop", None), getattr(session, "_z_near_landing", None))
        return _pin(snapshot) in owned or _retained(session, snapshot)
    return _ordinary_stop(stop)


def qualify(session, selector, guest_ms, timeout_ms):
    """Wait for a flat DOS program only from an ordinary initial pause."""
    if type(guest_ms) is not int or not 0 <= guest_ms <= 60000:
        raise ValueError("qualification_guest_ms must be 0..60000")
    deadline = request_deadline(session, timeout_ms)
    status = session._raw_status()
    _check_sample_support(session, status)
    used = 0
    program = status["program"]
    start = status["activity"]["emulated_ns"]
    while status["cpu_mode"] != "protected":
        if (not status["paused"] or not program or not _ordinary_stop(status["stop"])
                or status["program"] != program):
            raise RuntimeError("Foreign initial stop retained before selector qualification")
        if used >= guest_ms:
            raise ValueError("Flat32 qualification needs a protected-mode pause")
        interval = min(guest_ms - used, 2)
        reply = session.run(guest_ms=interval, fast_forward=False, stop_on_hook=True,
                            timeout_ms=_left(deadline))
        if reply.get("hook_hits") or reply.get("outcome") != "guest_time":
            raise RuntimeError("Another debugger stop interrupted selector qualification")
        status = session._raw_status()
        used = max(used + interval, (status["activity"]["emulated_ns"] - start + 999999) // 1000000)
    snapshot = observe(session, selector)
    if snapshot["stop"]["program"] != program or not eligible(session, snapshot):
        raise RuntimeError("Foreign debugger stop retained before near call")
    return snapshot, used


def _address(n, length, label):
    if type(n) is not int or not (0x500 <= n <= 0xa0000 - length
                                  or 0x100000 <= n <= 0x1000000 - length):
        raise ValueError(f"{label} must be an ordinary non-wrapping DOS RAM address")
    return n


def candidate(session, snapshot, callsite):
    _address(callsite, 20, "callsite")
    raw = read_at(session, snapshot, callsite, 5, space="code")
    if raw[0] != 0xe8:
        raise ValueError("Expected an original E8 near call at this site")
    entry = callsite + 5 + int.from_bytes(raw[1:], "little", signed=True)
    _address(entry, 16, "callee")
    signature = read_at(session, snapshot, entry, 16, space="code")
    return dict(callsite=callsite, call_hex=raw.hex(), entry=entry, signature_hex=signature.hex())


def _cpu(x):
    return dict(cpu_mode="protected", code_bits=32, instruction_pointer=hex(x["ip"]),
                flags=hex(x["flags"]), general={k: hex(v) for k, v in x["general"].items()},
                segments={k: hex(v) for k, v in x["segments"].items()},
                state_seq=x["state_seq"], stop_seq=x["stop_seq"], icount=x["icount"])


def _same_source(a, b):
    if (a["run"] != b["run"] or a["status"]["instance"] != b["status"]["instance"]
            or a["stop"]["program"] != b["stop"]["program"]
            or a["raw"]["system"]["segments"]["cs"] != b["raw"]["system"]["segments"]["cs"]
            or a["raw"]["system"]["segments"]["ss"] != b["raw"]["system"]["segments"]["ss"]):
        raise RuntimeError("Different protected guest or caller mapping")


def _budget(before, after, ms):
    _same_source(before, after)
    delta = after["status"]["activity"]["emulated_ns"] - before["status"]["activity"]["emulated_ns"]
    if not 0 <= delta <= ms * 1000000:
        raise RuntimeError("Guest interval exceeded the requested near call budget")


def _step(session, before, selector, deadline):
    reply = session.step(count=1, mode="into", timeout_ms=_left(deadline))
    if (reply.get("reason") != "step" or reply.get("outcome") != "step" or reply.get("hook_hits")
            or reply.get("run") != before["run"] or reply.get("steps") != 1):
        raise RuntimeError("Another debugger stop interrupted a near call step")
    current = observe(session, selector)
    _same_source(before, current)
    if (current["status"]["stop"]["reason"] != "step" or current["icount"] != before["icount"] + 1
            or current["stop_seq"] <= before["stop_seq"]
            or any(reply[k] != current[k] for k in ("icount", "state_seq", "stop_seq"))):
        raise RuntimeError("Different step observed at a protected stop")
    return current


def _seek(session, selector, address, guest_ms, deadline, *, trigger=None):
    """Release only our point. Never continue an unrelated stop."""
    _address(address, 1, "execution site")
    status = session._raw_status()
    _check_sample_support(session, status)
    if address >= 0x100000 and status["cpu_mode"] != "protected":
        status = qualify(session, selector, min(1000, guest_ms), _left(deadline))[0]["status"]
    if status["cpu_mode"] == "protected":
        before = observe(session, selector)
        if not eligible(session, before):
            raise RuntimeError("Foreign debugger stop retained before reaching the requested address")
        if before["ip"] == address:
            if trigger is not None:
                raise ValueError("Already at the requested site, omit trigger")
            return before
    elif not status.get("paused") or not _ordinary_stop(status["stop"]) or not status.get("program"):
        raise RuntimeError("Foreign initial stop before reaching the requested address")
    points = []
    arm_points(session, [address], points)
    key = points[0]["breakpoint_id"]
    try:
        hit = False
        if trigger is not None:
            try:
                result = trigger()
            except Exception:
                if session._raw_status()["stop"].get("breakpoint") != key:
                    raise
                result = {}
            after = session._raw_status()
            hit = after["stop"].get("breakpoint") == key
            if not hit and (not _ordinary_stop(after["stop"]) or _trigger_has_stop(result)):
                raise RuntimeError("Another debugger stop interrupted the capture trigger")
        if not hit:
            reply = session.run(guest_ms=guest_ms, fast_forward=False, timeout_ms=_left(deadline),
                                stop_on_hook=True)
            if (reply.get("outcome") != "breakpoint" or reply.get("breakpoint_id") != key
                    or reply.get("hook_hits")):
                raise RuntimeError("Callsite not reached, current debugger stop retained")
        item = observe(session, selector, expected_ip=address)
        stop = item["status"]["stop"]
        if (item["stop"]["program"] != status["program"] or stop.get("reason") != "breakpoint"
                or stop.get("breakpoint") != key or item["status"]["instance"] != status["instance"]
                or item["stop_seq"] <= status["stop_seq"]):
            raise RuntimeError("Unconfirmed breakpoint during near call")
    finally:
        with session.probe.request_budget(None):
            cleanup_points(session, points)
    current = observe(session, selector, expected_ip=address)
    if _pin(item) != _pin(current):
        raise RuntimeError("Callsite changed during point cleanup")
    session._z_near_landing = _pin(current)
    return current


def _arguments(session, snapshot, selected, initial, size):
    rows = []
    context = snapshot["stop"]["address_context"]
    for name in selected:
        value = initial["general"][name.lower()]
        row = dict(register=name.upper(), value=value, pointer_hypothesis=None)
        if 0x1000 <= value <= 0x100000000 - size:
            try:
                qualify_ram(context, "linear", value, size)
            except ValueError:
                row["pointer_read_error"] = "Outside verified guest RAM"
            else:
                raw = read_at(session, snapshot, value, size)
                sample = dict(address=value, hex=raw.hex(), bytes=size,
                              claim="Bytes under an unverified linear pointer hypothesis.")
                end = raw.find(b"\0")
                if end >= 0 and all(32 <= b < 127 for b in raw[:end]):
                    sample.update(c_string=raw[:end].decode("ascii"), c_string_bytes=end + 1)
                row["pointer_hypothesis"] = sample
        rows.append(row)
    return rows


def _decode_at(session, current, ip):
    from capstone import Cs, CS_ARCH_X86, CS_MODE_32
    raw = read_at(session, current, ip, min(15, current["cs_limit"] - ip + 1), space="code")
    ins = next(iter(Cs(CS_ARCH_X86, CS_MODE_32).disasm(raw, ip, 1)), None)
    if ins is None:
        raise ValueError("No decodable continuation instruction")
    return dict(address=ip, size=ins.size, hex=ins.bytes.hex(), mnemonic=ins.mnemonic, operands=ins.op_str)


def _continue(session, current, count, deadline, trace, expected=None):
    for index in range(count):
        instruction = _decode_at(session, current, current["ip"])
        if expected is not None and instruction != expected[index]["instruction"]:
            raise RuntimeError("Continuation differs from the observed path")
        before = current
        current = _step(session, before, before["segments"]["cs"], deadline)
        trace.append(dict(instruction=instruction, before_registers=_cpu(before),
                          after_registers=_cpu(current), step_result={"reason": "step"}))
    return current


def _follow(session, before, site, deadline, guest_ms):
    """Witness the original direct call, the pushed address and the return."""
    selector = before["segments"]["cs"]
    after = _step(session, before, selector, deadline)
    expected = site["callsite"] + 5
    if (after["ip"] != site["entry"] or after["esp"] != before["esp"] - 4
            or after["segments"] != before["segments"] or after["flags"] != before["flags"]
            or any(v != after["general"][k] for k, v in before["general"].items() if k != "esp")
            or read_at(session, after, after["esp"], 4, space="stack") != expected.to_bytes(4, "little")
            or read_at(session, after, after["ip"], 16, space="code").hex() != site["signature_hex"]):
        raise RuntimeError("Unconfirmed call target, stack or pushed return address")
    returned = _seek(session, selector, expected, guest_ms, deadline)
    proof = return_evidence(before, returned, expected)
    _budget(before, returned, guest_ms)
    if not proof["return_address_matches"] or proof["retired_instructions"] < 2:
        raise RuntimeError("Unobserved guest return")
    return returned, proof


def _control(session, before, deadline, op, **params):
    action = dict(op=op, selector=before["segments"]["cs"], **params)
    instance = before["status"]["instance"]
    if instance != session.probe.native_instance:
        raise ValueError("Different native instance")
    result = session.probe.native_control("near_frame", {"action": action, "instance": instance},
                                          if_state_seq=before["state_seq"], timeout=_left(deadline)/1000)
    # Controls and register replies echo the state/stop pair. The
    # instance is mandatory on both bracketing status observations.
    after = session._raw_status()
    if (result.get("instance", instance) != instance or after.get("instance") != instance
            or session.run_id != before["run"] or after.get("program") != before["stop"]["program"]
            or after.get("paused") is not True or after.get("op") is not None
            or any(type(result.get(k)) is not int or result[k] != after[k]
                   for k in ("state_seq", "stop_seq"))):
        raise RuntimeError("Near frame reply belongs to a different guest or pause")
    return result


def _confirm_return(session, snapshot, deadline, ticket):
    receipt = _control(session, snapshot, deadline, "returned", ticket=ticket)
    if (receipt.get("ok") is not True or receipt.get("returned") != ticket
            or any(receipt.get(k) != snapshot[k] for k in ("state_seq", "stop_seq"))):
        raise RuntimeError("Guest return was not confirmed by this emulator")


def _available(ctx):
    if ctx.state.get("native_call_pending") or ctx.state.get("native_contract_pending"):
        raise ValueError("A previous invocation needs recovery")
    if ctx.state.get("native_capture_watch", {}).get("phase") in (
            "armed", "arming", "cleanup_failed", "finish_failed"):
        raise ValueError("Finish or cancel the active capture watch first")


def _frozen(contract):
    # The human-readable contract is evidence, never authority to load a
    # CPU. Match every field which could affect replay, including bounds.
    linked = {k: v for k, v in contract.items() if k not in ("path", "argument_changes")}
    return json.dumps(linked, sort_keys=True, allow_nan=False, separators=(",", ":"))


def capture_native_call(ctx, name, callsite, code_selector, *, argument_registers=None,
                        argument_bytes=64, stack_bytes=4112, execute=True,
                        continuation_steps=0, guest_ms=5000, timeout_ms=10000,
                        trigger=None, replace=False):
    options = dict(argument_registers=argument_registers, argument_bytes=argument_bytes,
                   stack_bytes=stack_bytes, execute=execute, continuation_steps=continuation_steps,
                   guest_ms=guest_ms, timeout_ms=timeout_ms, replace=replace)
    check_capture(name, callsite, code_selector, **options)
    if trigger is not None and not callable(trigger):
        raise ValueError("Expected a trusted controller trigger")
    _available(ctx)
    session = ctx.d
    saved = ctx.state.setdefault("native_call_contracts", {})
    if name in saved and not replace:
        raise ValueError("Capture already exists, set replace=true to observe another call")
    selected = REGISTERS if argument_registers is None else argument_registers
    with bounded(session, timeout_ms) as deadline:
        record = dict(format="fdisbull-native-call-contract-1", name=name, status="capturing",
                      runtime=_identity(ctx), backend="rust-dos", callsite=callsite,
                      code_selector=code_selector, phase="reaching_callsite",
                      scope="One original direct near call in this live protected DOS session.")
        ctx.state["native_capture_pending"] = record
        try:
            before = _seek(session, code_selector, callsite, guest_ms, deadline, trigger=trigger)
            site = candidate(session, before, callsite)
            start = before["esp"] - min(4096, stack_bytes - 16)
            stack = read_at(session, before, start, stack_bytes, space="stack")
            record.update(site, return_address=callsite + 5, phase="inputs_captured",
                          entry_conditions=dict(cpu_mode="protected", code_selector=code_selector,
                                                vm_flag_clear=True, segments=_cpu(before)["segments"],
                                                registers=_cpu(before),
                                                stack=dict(address=start, bytes=stack_bytes, hex=stack.hex())),
                          arguments=_arguments(session, before, selected, before, argument_bytes),
                          continuation=[])
            record["return_instruction"] = _decode_at(session, before, callsite + 5)
            if execute:
                receipt = _control(session, before, deadline, "remember", site=callsite, stack_bytes=stack_bytes)
                if (receipt.get("ok") is not True or type(receipt.get("mark")) is not int
                        or receipt.get("entry") != site["entry"] or receipt["state_seq"] != before["state_seq"]):
                    raise RuntimeError("Invalid original caller ticket")
                # Remember can evict a ticket even if the new call stops
                # short of its return. Keep the old observation as evidence.
                expired = receipt.get("expired")
                if expired is not None:
                    for prior, item in saved.items():
                        if item.get("mark") == expired:
                            getattr(session, "_z_observed", {}).pop(prior, None)
                record["phase"] = "executing_original_call"
                returned, proof = _follow(session, before, site, deadline, guest_ms)
                if proof["returned_stack_matches"] and proof["returned_segments_match"]:
                    _confirm_return(session, returned, deadline, receipt["mark"])
                record.update(proof, phase="returned", return_registers=_cpu(returned),
                              post_arguments=_arguments(session, returned, selected, before, argument_bytes))
                last = _continue(session, returned, continuation_steps, deadline, record["continuation"])
                _budget(before, last, guest_ms)
                record["status"] = "returned"
                record["mark"] = receipt["mark"]
            else:
                record["status"] = "inputs_observed"
            record["phase"] = "complete"
            if not hasattr(session, "_z_observed"):
                session._z_observed = {}
            session._z_observed[name] = _frozen(record)
            saved[name] = record
            ctx.state.pop("native_capture_pending")
            return record
        except Exception as error:
            record.update(status="failed", error=f"{type(error).__name__}: {error}")
            raise
