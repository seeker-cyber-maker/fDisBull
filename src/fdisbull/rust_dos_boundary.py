"""Observed paused DOS boundaries and register/byte-checked single fetches."""

from iced_x86 import Decoder

from .rust_dos_trace import _native_hex, _real_snapshot


class UnqualifiedBoundary(ValueError):
    """No exact source-boundary claim can be made from this observation."""


def condition_taken(code, flags):
    cf, pf, zf, sf, of = (bool(flags & mask) for mask in (1, 4, 64, 128, 2048))
    even = (of, cf, zf, cf or zf, sf, pf, sf != of, zf or sf != of)
    return even[(code & 15) >> 1] != bool(code & 1)


def _registers(raw):
    values = {key: _native_hex(raw, key, 8) for key in (
        "eax", "ebx", "ecx", "edx", "esi", "edi", "ebp", "esp", "eip", "eflags")}
    values.update({key: _native_hex(raw, key, 4) for key in ("cs", "ds", "es", "ss", "fs", "gs")})
    return values


def observe(session, *, layered=False):
    """Read a verified full instruction from one unpaged, 16-bit DOS stop."""
    status = session._raw_status()
    session._check_program(status)
    if (status.get("paused") is not True or any(type(status.get(key)) is not int
            for key in ("state_seq", "stop_seq", "icount"))):
        raise UnqualifiedBoundary("Expected an identified, paused DOS instruction boundary")
    raw = session.probe.registers()
    regs = _registers(raw)
    cs, ip = regs["cs"], regs["eip"]
    system = raw.get("system") or {}
    mode = system.get("mode")
    code = system.get("segments", {}).get("cs", {})
    cr0 = _native_hex(raw, "cr0", 8)
    if (mode not in ("real", "v86") or status.get("cpu_mode") != mode
            or system.get("code32") is not False or cr0 & 0x80000000
            or bool(regs["eflags"] & 0x20000) != (mode == "v86")
            or bool(cr0 & 1) != (mode == "v86")
            or _native_hex(code, "base", 8) != cs * 16 or _native_hex(code, "limit", 8) != 0xFFFF
            or _native_hex(raw, "ip", 4) != ip or status.get("cs_ip") != f"{cs:04X}:{ip:04X}"
            or any(raw.get(key) != status[key] for key in ("state_seq", "stop_seq"))):
        raise UnqualifiedBoundary("Unqualified DOS mode, segment or stopped PC")
    address = dict(space="segmented", segment=hex(cs), offset=hex(ip))
    project = session.project_address(address)
    if project is None:
        raise UnqualifiedBoundary("Stopped PC is outside the mapped DOS image")
    dos, _ = session._dos_mapping()
    index = int(project, 16) - dos["image_base"]
    length = min(15, 0x10000 - ip, dos["module_size"] - index)
    memory = bytes.fromhex(session.memory(address, length=length)["hex"])
    ram = memory
    if layered:
        memory = session._overlay_view(cs * 16 + ip, ram, ip=ip)
    instruction = Decoder(16, memory, ip=ip).decode()
    observed = memory[:instruction.len]
    verified = observed == session._expected_image()[index:index + len(observed)]
    if instruction.is_invalid or len(observed) != instruction.len or (not layered and not verified):
        raise UnqualifiedBoundary("Invalid, truncated or modified DOS instruction")
    after = session._raw_status()
    if any(after.get(k) != status[k] for k in ("paused", "state_seq", "stop_seq", "icount", "cs_ip")):
        raise UnqualifiedBoundary("Stop changed during instruction observation")
    return dict(registers=regs, address=address, cpu_mode=mode, code_bits=16,
                real_boundary=_real_snapshot(status, raw) if mode == "real" else None,
                state_seq=status["state_seq"], stop_seq=status["stop_seq"], icount=status["icount"],
                stop_reason=(status.get("stop") or {}).get("reason"), program=status.get("program"),
                project_address=project, execution_bytes=observed.hex(), static_bytes_verified=verified,
                ram_bytes=ram[:instruction.len].hex(),
                observation=dict(registers_stage="before-instruction", instruction_completed=False,
                                 flags_materialized=True, evidence="paused DOS instruction boundary"))


def advance(session, before, *, timeout_ms, retain=False, verify_stops=False, capture_page=False):
    """Guard a single step by stop identity and check what was actually fetched."""
    if ((getattr(session, "_cpu_delta_history", None) or {}).get("frozen")
            and not getattr(session, "_cpu_delta_busy", False)):
        raise UnqualifiedBoundary("CPU delta partial state is frozen, step refused")
    probe = session.probe
    status = session._raw_status()
    trace = status.get("trace") or {}
    total = trace.get("total_recorded")
    if (status.get("paused") is not True or status.get("state_seq") != before["state_seq"]
            or trace.get("enabled") is not False or trace.get("active") is not False
            or type(total) is not int):
        raise UnqualifiedBoundary("Paused state changed or another native trace is active")
    armed, dispatched = True, False
    try:
        ack = probe._json_request("POST", "/api/trace", {"count": 1, "clear": False},
                                  if_state_seq=before["state_seq"], timeout=timeout_ms / 1000)
        if ack.get("remaining") != 1 or ack.get("total_recorded") != total:
            raise UnqualifiedBoundary("Native trace did not confirm one fetch")
        dispatched = True
        step = probe._json_request("POST", "/api/control/step", {"count": 1, "timeout_ms": timeout_ms},
                                   if_state_seq=before["state_seq"], timeout=timeout_ms / 1000)
        if step.get("paused") is not True:
            raise UnqualifiedBoundary("Single step did not confirm pause")
        dispatched = False
        if step.get("reason") != "step" and not (verify_stops and step.get("reason") in
                                                 ("breakpoint", "watchpoint")):
            return step
        page = probe.trace_query(last_n=1)
        entries = page.get("entries")
        if (not isinstance(entries, list) or len(entries) != 1 or page.get("next") != total + 1
                or page.get("count") != 1 or page.get("dropped") != 0 or page.get("truncated") is not False
                or page.get("stop_seq") != step.get("stop_seq")
                or step.get("icount") != before["icount"] + 1):
            raise UnqualifiedBoundary("Incomplete native single-step trace")
        armed = False  # A counted one-fetch recording disables itself.
        fetch = entries[0]
        if (fetch.get("icount") != before["icount"] or fetch.get("code32") is not False
                or _registers(fetch) != before["registers"]
                or bytes.fromhex(fetch.get("bytes", "")).hex() != before["execution_bytes"]):
            raise UnqualifiedBoundary("Actual native fetch differs from the paused boundary")
        if retain or capture_page:
            fetch.pop("real_boundary", None)
            if before.get("real_boundary"):
                fetch["real_boundary"] = before["real_boundary"]
        if capture_page:
            step["trace_page"] = page
        if retain:
            artifact = session._store_trace("boundary-fetch.json", 1, step, page)
            step["trace_artifact"] = artifact["artifact"]
        return step
    except BaseException as error:
        if dispatched:
            try:
                session._paused_status()
            except BaseException as cleanup:
                error.add_note(f"Could not confirm pause: {cleanup}")
                session._close_after_error(error)
        raise
    finally:
        if armed and not session.closed:
            try:
                with probe.request_budget(None):
                    probe.trace_stop(timeout=2.0)
            except BaseException as error:
                session._close_after_error(error)
                raise
