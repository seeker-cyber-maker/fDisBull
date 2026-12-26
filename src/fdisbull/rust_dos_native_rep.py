"""Check one native REP restart against the complete and bounded string predictions."""

import time

from iced_x86 import Decoder

from .rust_dos_access import _instruction_plan, _native_index_groups
from .rust_dos_boundary import UnqualifiedBoundary, _registers, observe
from .rust_dos_native_fetch import _same, isolated
from .rust_dos_native_range import _verify
from .rust_dos_probe import RustDOSEditConflict


def _predict(session, before, operands, limit):
    regs = before["registers"]
    code = bytes.fromhex(before["execution_bytes"])
    indexed = 0x67 in code[:-1]
    if indexed and not _native_index_groups(session):
        raise UnqualifiedBoundary("Indexed restart needs negotiated native REP")
    count = regs["ecx"] if indexed else regs["ecx"] & 0xffff
    if (type(limit) is not int or not operands or not 0 < limit < count <= 4096
            or any(op.get("repeat_count", 0) <= limit for op in operands)):
        raise UnqualifiedBoundary("Expected a partial REP group before termination")
    raw = session.probe.registers()
    if _registers(raw) != regs or any(raw.get(k) != before[k] for k in ("state_seq", "stop_seq")):
        raise UnqualifiedBoundary("REP group lost its starting registers")
    ins = Decoder(16, code, ip=regs["eip"]).decode()
    pc = regs["cs"] * 16 + regs["eip"]
    if any("w" in op["access"] and op["linear"] < pc + len(code)
           and pc < op["linear"] + op["length"] for op in operands):
        raise UnqualifiedBoundary("REP restart would overwrite its own instruction")

    # The reduced count exists only in the prediction. The interpreter
    # sees the original registers and owns the restart at the same IP.
    if indexed:
        from .rust_dos_strings import string_plan
        visited, expected = string_plan(session, ins, code, dict(regs, ecx=limit), raw,
                                        index32=True, native_group=True, max_string_bytes=4096 * 4)
        undefined = 0
    else:
        limited = dict(regs, ecx=(regs["ecx"] & 0xffff0000) | limit)
        visited, expected, undefined = _instruction_plan(session, ins, code, limited, raw)
    repeat = operands[0].get("repeat")
    if (len(visited) != len(operands) or expected["ecx"] != regs["ecx"] - count
            or expected["eip"] != regs["eip"] + len(code)
            or repeat and bool(expected["eflags"] & 0x40) != (repeat == "repe")):
        raise UnqualifiedBoundary("REP group would terminate before the predicted restart")
    expected.update(ecx=regs["ecx"] - limit, eip=regs["eip"])
    snapshots = []
    for full, part in zip(operands, visited, strict=True):
        size = limit * full["element_width"]
        skip = full["length"] - size if full["direction"] == "descending" else 0
        if (part["repeat_count"] != limit or part["linear"] != full["linear"] + skip or part["length"] != size
                or any(part[k] != full[k] for k in ("access", "segment", "direction", "element_width"))
                or any(part[k] != full[k][2 * skip:2 * (skip + size)] for k in ("before_hex", "after_hex"))):
            raise UnqualifiedBoundary("REP group differs from the initial operand prediction")
        location = dict(space="linear", offset=part["linear"])
        snapshots.append((part, location, bytes.fromhex(part["before_hex"])))
    return ins, visited, snapshots, expected, undefined, indexed, count


def native_group(session, before, operands, deadline, limit):
    """Dispatch one guarded handler, then check its transfer and resumed CPU."""
    initial = session._raw_status()
    if not isolated(session, before, initial, data_range=True):
        raise UnqualifiedBoundary("Expected an isolated REP instruction")
    ins, visited, snapshots, expected, undefined, indexed, count = _predict(session, before, operands, limit)
    first = visited[0]
    width = first["element_width"]
    offset = first["length"] - width if first["direction"] == "descending" else 0
    span = dict(linear=first["linear"] + offset, length=width, access=first["access"])
    payload = dict(span, cs_ip=initial["cs_ip"], program=session.initial_stop["stop"]["program"],
                   expected=list(bytes.fromhex(before["ram_bytes"])), stop_seq=before["stop_seq"],
                   max_steps=1, rep_group=limit)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("REP deadline expired before native dispatch")
    accepted = False
    try:
        reply = session.probe.native_control("run_data", payload, if_state_seq=before["state_seq"], timeout=remaining)
        accepted = True
        raw = session.probe.registers()
        status = session._raw_status()
        outcome, stop, steps = _verify(session, initial, reply, status, raw, payload,
                                       dict(span, breakpoint_id="rep-first-element"))
        if outcome != "breakpoint" or steps != 1:
            raise UnqualifiedBoundary("Native REP handler did not reach a data stop")
        hit = status["stop"]["data_watch"]["hit"]
        rep = hit.get("rep")
        if (not isinstance(rep, dict) or rep.get("restarted") is not True
                or any(type(rep.get(k)) is not int or rep[k] != n for k, n in
                       (("before", count), ("after", count - limit), ("iterations", limit)))):
            raise UnqualifiedBoundary("Native REP restart count mismatch")
        access = stop["data_access"]
        transfer = access["native_data_access"]
        if (hit.get("cs_ip") != initial["cs_ip"] or access["execution_bytes"] != before["execution_bytes"]
                or transfer["order"] != 0 or any(access[k] != span[k] for k in span)
                or any(access[k] != first[k][2 * offset:2 * (offset + width)] for k in ("before_hex", "after_hex"))):
            raise UnqualifiedBoundary("Native REP first transfer differs from the prediction")
        final, visited = session._check_access_endpoint(
            before, reply, raw, ins, visited, snapshots, indexed, expected, undefined, None)
        resumed = observe(session)
        if (not isolated(session, resumed, final, data_range=True) or resumed["registers"] != expected
                or resumed["execution_bytes"] != before["execution_bytes"] or not _same(final["stop"], status["stop"])
                or session._guest_ns(final) != session._guest_ns(status)
                or session._guest_ns(final) < session._guest_ns(initial)):
            raise UnqualifiedBoundary("REP restart CPU or instruction readback mismatch")
    except BaseException as error:
        if not accepted and isinstance(error, RustDOSEditConflict):
            try:
                current = session._raw_status()
                unchanged = isolated(session, before, current, data_range=True) and _same(current["stop"], initial["stop"])
            except BaseException as check:
                error.add_note(f"Could not verify refused REP group: {check}")
            else:
                if unchanged:
                    raise
        if not session.closed:
            session._close_after_error(error)
        raise

    receipt = dict(project_instruction=before["project_address"], original_cx=count, executed=limit,
                   remaining_cx=count - limit, restart_ip=expected["eip"], register_edits=[], native_restart=True,
                   timing_reproduced=False, fetched_state_seq=before["state_seq"], step_stop_seq=final["stop_seq"],
                   restart_state_seq=final["state_seq"], native_data_op=reply["op"], native_data_access=transfer)
    if indexed:
        receipt.update(address_bits=32, original_ecx=count, remaining_ecx=count - limit)
    # The native watch covers only the first operand's first element.
    # Other operands are qualified by the independent endpoint checks.
    visited[0].update(native_data_access=transfer.copy(), native_data_op=reply["op"])
    for op in visited:
        op.update(stop_unit="rep_group", requested_count=count, rep_restart=receipt)
    return final, visited
