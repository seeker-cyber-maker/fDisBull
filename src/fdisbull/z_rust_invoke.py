"""Keep the original executable intact during a scoped near-call trial.

A captured name can select only a frame observed by this live debugger.
Replay consumes the emulator's private frame. The JSON copy is checked
as evidence, never interpreted as machine state. A failed or uncertain
operation keeps its phase and the current stop for inspection.
"""

from copy import deepcopy

from .rust_dos_probe import RustDOSNearRefusal
from .z_call_contract import REGISTERS, _identity
from .z_rust_near import (WINDOW, _address, _available, _budget, _confirm_return, _continue, _control, _cpu,
                          _follow, _frozen, _left, _same_source, _seek, bounded, candidate, qualify)
from .z_rust_pause import observe, read_at


def _ascii(value, capacity, name):
    if (type(value) is not str or not len(value) < capacity
            or any(not 32 <= ord(c) <= 126 for c in value)):
        raise ValueError(f"{name} needs printable ASCII within the observed string capacity")


def _args(values, *, strings=False):
    if values is None:
        return {}
    if type(values) is not dict:
        raise ValueError("Expected a map of argument registers")
    result = {}
    for name, value in values.items():
        if type(name) is not str or name.upper() not in REGISTERS or name.lower() in result:
            raise ValueError("Use distinct 32-bit argument registers other than ESP")
        if strings:
            _ascii(value, 256, name)
        elif type(value) is not int or not 0 <= value < 1 << 32:
            raise ValueError("Argument values must be unsigned 32-bit integers")
        result[name.lower()] = value
    return result


def check_invoke(entry, boundary, code_selector, expected_hex, directory=None, args=None):
    if type(code_selector) is not int or not 1 <= code_selector <= 65535:
        raise ValueError("code_selector must be 1..65535")
    if type(expected_hex) is not str or len(expected_hex) > 1024:
        raise ValueError("expected_hex must identify 8..256 bytes")
    sig = bytes.fromhex(expected_hex)
    if not 8 <= len(sig) <= 256:
        raise ValueError("expected_hex must identify 8..256 bytes")
    _address(entry, len(sig), "entry")
    _address(boundary, 32, "boundary")
    if entry < boundary + 32 and boundary < entry + len(sig):
        raise ValueError("Caller window overlaps target code")
    registers = _args(args)
    if directory is not None:
        _ascii(directory, 16, "directory")
        if "eax" in registers:
            raise ValueError("directory conflicts with an explicit EAX")
    return sig, registers


def check_replay(*, args=None, string_args=None, reentry=True, continuation_steps=0,
                 guest_ms=5000, timeout_ms=10000, qualification_guest_ms=1000):
    if reentry is not True:
        raise ValueError("Reentry requires explicit acceptance of the captured caller")
    for key, value, lo, hi in (("continuation_steps", continuation_steps, 0, 32),
                               ("guest_ms", guest_ms, 1, 3600000),
                               ("timeout_ms", timeout_ms, 1, 600000),
                               ("qualification_guest_ms", qualification_guest_ms, 0, 60000)):
        if type(value) is not int or not lo <= value <= hi:
            raise ValueError(f"{key} must be {lo}..{hi}")
    registers = _args(args)
    strings = _args(string_args, strings=True)
    if registers.keys() & strings.keys():
        raise ValueError("String overrides conflict with integer arguments")
    return registers, strings


def _begin(ctx, key, pending, before, deadline, op, windows, **params):
    """Retire a recovery hold only on an explicit refusal at the unchanged pause."""
    session = ctx.d
    ctx.state[key] = pending
    try:
        return _control(session, before, deadline, op, **params)
    except RustDOSNearRefusal as error:
        detail = error.detail
        if (detail["action"] != op or detail["instance"] != before["status"]["instance"]
                or (detail["state_seq"], detail["stop_seq"]) != (before["state_seq"], before["stop_seq"])):
            raise RuntimeError("Frame refusal does not match the requested pause") from error
        after = observe(session, before["segments"]["cs"], expected_ip=before["ip"])
        _same_source(before, after)
        if (_cpu(before) != _cpu(after) or before["raw"]["system"] != after["raw"]["system"]
                or before["status"]["stop"] != after["status"]["stop"]
                or before["status"]["activity"]["emulated_ns"] != after["status"]["activity"]["emulated_ns"]
                or after["status"].get("op") is not None
                or any(read_at(session, after, a, len(data), space=space) != data for a, data, space in windows)
                or ctx.d is not session or ctx.state.get(key) is not pending):
            raise RuntimeError("Could not confirm unchanged guest after frame refusal") from error
        del ctx.state[key]
        raise


def _restore(session, before, current, pending, deadline, windows):
    """Confirm the CPU and every borrowed byte after the acknowledgement."""
    _same_source(before, current)
    ticket = pending["ticket"]
    pending["phase"] = "restoring"
    reply = _control(session, current, deadline, "restore", ticket=ticket, at=current["ip"])
    if reply.get("ok") is not True or reply.get("restored") != ticket:
        raise RuntimeError("Unconfirmed caller restoration")
    pending["phase"] = "checking_restoration"
    restored = observe(session, before["segments"]["cs"], expected_ip=before["ip"])
    _same_source(before, restored)
    if (any(restored[key] != before[key] for key in ("general", "segments", "flags"))
            or restored["state_seq"] <= current["state_seq"] or restored["icount"] != current["icount"]
            or restored["status"]["stop"]["reason"] != "request"
            or any(reply[key] != restored[key] for key in ("state_seq", "stop_seq"))):
        raise RuntimeError("Restored caller CPU differs")
    for address, prior, space in windows:
        if read_at(session, restored, address, len(prior), space=space) != prior:
            raise RuntimeError(f"Restored caller {space} differs")
    pending["phase"] = "restored"
    return restored


def _notify(session, operation, result):
    session._event(operation, dict(backend="rust-dos", run=session.run_id, entry=result["entry"],
                                   returned_eax=result["returned_eax"], cpu_restored=True))


def invoke_native(ctx, entry, boundary, code_selector, expected_hex, directory=None, args=None):
    sig, registers = check_invoke(entry, boundary, code_selector, expected_hex, directory, args)
    _available(ctx)
    session = ctx.d
    with bounded(session, 10000) as deadline:
        before = _seek(session, code_selector, boundary, 5000, deadline)
        if read_at(session, before, entry, len(sig), space="code") != sig:
            raise ValueError("Callee signature differs at the qualified boundary")
        original = read_at(session, before, boundary, 32, space="code")
        start = before["esp"] - 4096
        stack = read_at(session, before, start, WINDOW, space="stack")
        if any(at < start + WINDOW and start < at + size for at, size in
               ((entry, len(sig)), (boundary, 32))):
            raise ValueError("Caller or callee overlaps the borrowed stack")
        _left(deadline)
        pending = dict(phase="requesting", entry=entry, boundary=boundary, code_selector=code_selector,
                       registers=_cpu(before), stack_address=start, stack_hex=stack.hex())
        windows = [(start, stack, "stack"), (entry, sig, "code"), (boundary, original, "code")]
        try:
            reply = _begin(ctx, "native_call_pending", pending, before, deadline, "invoke", windows,
                           boundary=boundary, entry=entry, signature=list(sig), args=registers,
                           directory=directory, timeout_ms=_left(deadline))
        except Exception as error:
            # A lost response can belong to a running guest. Never resubmit.
            try:
                with session.probe.request_budget(None):
                    if session._raw_status().get("paused") is not True:
                        session._paused_status()
            except Exception as pause_error:
                error.add_note(f"Could not confirm the paused state: {pause_error}")
                session._close_after_error(error)
            raise
        pending["phase"] = "checking_return"
        ticket = reply.get("op")
        if (type(ticket) is not int or ticket <= 0 or reply.get("reason") != "call_return"
                or reply.get("superseded_by") is not None):
            raise RuntimeError("Intervening debugger stop retained during original near call")
        pending["ticket"] = ticket
        current = observe(session, code_selector, expected_ip=boundary)
        stop = current["status"]["stop"]
        if (stop.get("reason") != "call_return" or stop.get("call") != dict(id=ticket, depth=0)
                or current["icount"] <= before["icount"] or current["state_seq"] <= before["state_seq"]
                or before["esp"] != current["esp"] or before["segments"] != current["segments"]
                or any(reply[k] != current[k] for k in ("state_seq", "stop_seq"))):
            raise RuntimeError("Unconfirmed guest near return")
        _same_source(before, current)
        pending.update(phase="callee_returned", returned_registers=_cpu(current))
        restored = _restore(session, before, current, pending, deadline, windows)
        result = dict(entry=hex(entry), boundary=hex(boundary), returned_eax=_cpu(current)["general"]["eax"],
                      code_restored=True, code_patched=False, stack_window_bytes=WINDOW, stack_restored=True,
                      registers_restored=True, ui_input=False, callee_effects="retained",
                      backend="rust-dos", stop_seq=restored["stop_seq"])
        _notify(session, "invoke-native", result)
        ctx.state.pop("native_call_pending")
        return result


def _observed(ctx, contract):
    if (type(contract) is not dict or contract.get("format") != "fdisbull-native-call-contract-1"
            or contract.get("backend") != "rust-dos" or contract.get("status") != "returned"
            or contract.get("returned_stack_matches") is not True
            or contract.get("returned_segments_match") is not True
            or contract.get("return_address_matches") is not True):
        raise ValueError("Expected a returned call with a matching stack and segments")
    if contract.get("runtime") != _identity(ctx):
        raise ValueError("Capture belongs to another live runtime")
    name = contract.get("name")
    if type(name) is not str or getattr(ctx.d, "_z_observed", {}).get(name) != _frozen(contract):
        raise ValueError("Unknown, changed or superseded capture")
    return deepcopy(contract)


def invoke_captured_call(ctx, contract, *, args=None, string_args=None, reentry=True,
                         continuation_steps=0, guest_ms=5000, timeout_ms=10000,
                         qualification_guest_ms=1000):
    registers, strings = check_replay(args=args, string_args=string_args, reentry=reentry,
                                      continuation_steps=continuation_steps, guest_ms=guest_ms,
                                      timeout_ms=timeout_ms, qualification_guest_ms=qualification_guest_ms)
    _available(ctx)
    saved = _observed(ctx, contract)
    if continuation_steps > len(saved["continuation"]):
        raise ValueError("Requested continuation was never observed")
    from .z_rust_requests import check_replay_strings
    pointers = check_replay_strings(saved, strings)
    session = ctx.d
    site, selector = saved["callsite"], saved["code_selector"]
    entry, mark = saved["entry_conditions"], saved["mark"]
    stack = entry["stack"]
    with bounded(session, timeout_ms) as deadline:
        before, used = qualify(session, selector, qualification_guest_ms, _left(deadline))
        if _cpu(before)["segments"] != entry["segments"]:
            raise ValueError("Current segments differ from captured caller")
        original = candidate(session, before, site)
        if any(original[k] != saved[k] for k in original):
            raise ValueError("Original callsite or callee signature changed")
        windows = [(stack["address"], read_at(session, before, stack["address"],
                                              stack["bytes"], space="stack"), "stack")]
        for key in strings:
            pointer = pointers[key]
            at, size = pointer["address"], pointer["c_string_bytes"]
            text = read_at(session, before, at, size)
            if text != bytes.fromhex(pointer["hex"])[:size]:
                raise ValueError("Original string no longer matches the observation")
            windows.append((at, text, "data"))
        _left(deadline)
        pending = dict(name=saved["name"], phase="requesting", current_registers=_cpu(before),
                       stack_address=stack["address"], original_stack_hex=windows[0][1].hex())
        code = [(site, bytes.fromhex(original["call_hex"]), "code"),
                (original["entry"], bytes.fromhex(original["signature_hex"]), "code")]
        reply = _begin(ctx, "native_contract_pending", pending, before, deadline, "replay", windows + code,
                       mark=mark, args=registers, strings=strings)
        if (reply.get("ok") is not True or reply.get("mark") != mark
                or type(reply.get("ticket")) is not int or reply["ticket"] <= 0):
            raise RuntimeError("Unconfirmed captured frame")
        pending.update(phase="caller_installed", ticket=reply["ticket"])
        caller = observe(session, selector, expected_ip=site)
        _same_source(before, caller)
        expected = {k: int(v, 16) for k, v in entry["registers"]["general"].items()}
        if (caller["general"] != {**expected, **registers}
                or caller["flags"] != int(entry["registers"]["flags"], 16)
                or caller["icount"] != before["icount"] or caller["state_seq"] <= before["state_seq"]
                or any(caller[k] != reply[k] for k in ("state_seq", "stop_seq"))
                or read_at(session, caller, stack["address"], stack["bytes"], space="stack").hex() != stack["hex"]):
            raise RuntimeError("Installed caller differs from the observed state")
        for key, value in strings.items():
            data = value.encode("ascii") + b"\0"
            if read_at(session, caller, pointers[key]["address"], len(data)) != data:
                raise RuntimeError("String argument differs before replay")
        pending["phase"] = "executing_original_call"
        returned, proof = _follow(session, caller, saved, deadline, guest_ms)
        if not proof["returned_stack_matches"] or not proof["returned_segments_match"]:
            raise RuntimeError("Replayed call did not preserve stack and segment context")
        _confirm_return(session, returned, deadline, pending["ticket"])
        pending.update(phase="callee_returned", returned_registers=_cpu(returned), continuation=[])
        last = _continue(session, returned, continuation_steps, deadline, pending["continuation"],
                         expected=saved["continuation"])
        _budget(caller, last, guest_ms)
        restored = _restore(session, before, last, pending, deadline, windows)
        if candidate(session, restored, site) != original:
            raise RuntimeError("Callsite or target changed during replay")
        result = dict(name=saved["name"], ui_input=False, code_patched=False, temporary_code_restored=True,
                      original_call_unchanged=True, qualification_guest_ms=used, entry=saved["entry"],
                      return_address=saved["return_address"], returned_registers=_cpu(returned),
                      returned_eax=_cpu(returned)["general"]["eax"], cpu_restored=True,
                      stack_window_restored=True, string_arguments_restored=True,
                      continuation=pending["continuation"], backend="rust-dos", stop_seq=restored["stop_seq"],
                      scope="Original near call replayed in this guest. Callee effects retained.")
        _notify(session, "invoke-captured-call", result)
        ctx.state.pop("native_contract_pending")
        return result
