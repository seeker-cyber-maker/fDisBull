"""Operation-scoped DOS data ranges with checked event and live endpoint evidence."""

import re
import time

import iced_x86 as ix

from .rust_dos_boundary import UnqualifiedBoundary, observe
from .rust_dos_native_fetch import _register_receipt, _same, isolated
from .rust_dos_probe import RustDOSEditConflict, RustDOSProbeError


def _require(ok, what):
    if not ok:
        raise RustDOSProbeError(f"Unconfirmed native data {what}")


def _integer(n, lo=0, hi=2**64 - 1):
    return type(n) is int and lo <= n <= hi


def _bytes(data, length=None):
    try:
        value = bytes.fromhex(data)
    except (ValueError, TypeError):
        raise RustDOSProbeError("Malformed native data bytes") from None
    _require(len(value) == length if length is not None else 1 <= len(value) <= 15, "byte count")
    return value


def _transfers(session, point, hit):
    """Check the first actual operand of each matching kind, including RMW order."""
    transfers = []
    for key in ("reads", "writes"):
        _require(_integer(hit.get(key), 0, 8192), "transfer count")
    for mode, key, count in (("r", "first_read", hit["reads"]), ("w", "first_write", hit["writes"])):
        item = hit.get(key)
        if not count:
            _require(item is None, "unexpected transfer")
            continue
        _require(isinstance(item, dict) and item.get("access") == mode, "direction")
        width, address = item.get("width"), item.get("linear")
        _require(_integer(width, 1, 4) and width in (1, 2, 4)
                 and _integer(address, 0x500, 0xa0000 - width)
                 and _integer(item.get("physical")) and item["physical"] == address
                 and address < point["linear"] + point["length"] and point["linear"] < address + width
                 and _integer(item.get("value"), 0, (1 << (width * 8)) - 1)
                 and _integer(item.get("order"), 0, hit["reads"] + hit["writes"] - count), "operand")
        old, new = _bytes(item.get("before"), width), _bytes(item.get("after"), width)
        _require(item.get("changed") is (old != new)
                 and session.memory({"space": "linear", "offset": address}, length=width)["hex"] == new.hex(),
                 "operand readback")
        # Only overlapping accesses are counted. An earlier MOVSW store
        # outside the watch can change the unwatched half of this read.
        lo = max(0, point["linear"] - address)
        hi = min(width, point["linear"] + point["length"] - address)
        value = item["value"].to_bytes(width, "little")
        if mode == "r" and item["order"] == 0:
            _require(value[lo:hi] == old[lo:hi], "initial read")
        if mode == "w" and hit["writes"] == 1:
            _require(value[lo:hi] == new[lo:hi], "final write")
        transfers.append(item)
    orders = [t["order"] for t in transfers]
    _require(orders and min(orders) == 0 and len(orders) == len(set(orders)), "transfer order")
    matching = [t for t in transfers if t["access"] in point["access"]]
    _require(matching, "range match")
    first = min(matching, key=lambda t: t["order"])
    _require(_same(first, hit.get("transfer")), "first matching transfer")
    return first


def _check_scalar_operand(ins, hit):
    """These handlers access exactly one whole memory operand, even on a one-byte watch."""
    m = ix.Mnemonic
    if ins.mnemonic not in (m.MOV, m.ADD, m.ADC, m.SUB, m.SBB, m.CMP, m.TEST,
                            m.AND, m.OR, m.XOR, m.INC, m.DEC):
        return
    destination = ins.op0_kind == ix.OpKind.MEMORY
    _require(destination or ins.op1_kind == ix.OpKind.MEMORY, "scalar memory operand")
    reads = not destination or ins.mnemonic != m.MOV
    writes = destination and ins.mnemonic not in (m.CMP, m.TEST)
    _require(hit["reads"] == int(reads) and hit["writes"] == int(writes), "scalar transfer counts")
    width = ix.MemorySizeExt.size(ins.memory_size)
    read, write = hit.get("first_read"), hit.get("first_write")
    if reads:
        _require(read["order"] == 0 and read["width"] == width
                 and read["value"] == int.from_bytes(_bytes(read["before"]), "little")
                 and (writes or not read["changed"]), "scalar read")
    if writes:
        _require(write["order"] == int(reads) and write["width"] == width
                 and write["value"] == int.from_bytes(_bytes(write["after"]), "little"), "scalar write")
    if reads and writes:
        _require(all(read[k] == write[k] for k in ("linear", "before", "after")), "scalar RMW snapshot")


def _point_stop(session, point, hit, op):
    _require(isinstance(hit, dict), "hit")
    first = _transfers(session, point, hit)
    site = hit.get("cs_ip")
    _require(isinstance(site, str) and re.fullmatch("[0-9A-F]{4}:[0-9A-F]{4}", site), "instruction address")
    cs, ip = (int(s, 16) for s in site.split(":"))
    address = cs * 16 + ip
    code = _bytes(hit.get("bytes"))
    decoded = ix.Decoder(16, code, ip=ip).decode()
    _require(f"{cs:04X}:{ip:04X}" == site and 0x500 <= address <= 0xa0000 - len(code)
             and not decoded.is_invalid and decoded.len == len(code), "instruction")
    _check_scalar_operand(decoded, hit)
    project = hex(address - session.delta) if session.runtime_base <= address < session.runtime_base + session.module_size else None
    # The instruction may have modified itself. The before-fetch code is
    # evidence from the interpreter, not a claim that RAM stayed unchanged.
    access = dict(access=first["access"], linear=first["linear"], length=first["width"],
                  before_hex=_bytes(first["before"]).hex(), after_hex=_bytes(first["after"]).hex(),
                  changed=first["changed"], hardware_bus_observed=False, native_fetch=True,
                  native_data_access=first.copy(), native_data_op=op,
                  instruction=dict(space="segmented", segment=hex(cs), offset=hex(ip)),
                  project_instruction=project, execution_bytes=code.hex(),
                  reads=hit["reads"], writes=hit["writes"], stop_unit="handler",
                  evidence="interpreter operand and instruction endpoint readback")
    key = point["breakpoint_id"]
    return dict(kind="breakpoint", breakpoint_id=key, breakpoint_ids=[key],
                data_access=access, data_accesses=[access], matched_operand_indices={key: [0]})


def _span(point):
    return {k: point[k] for k in ("linear", "length", "access")}


def _multi_stop(session, points, matches, op):
    """Each range counts only its overlapping transfers, including REP iterations."""
    indices, ids, operands = [], {}, []
    snapshots, counters = {}, {}
    witnessed = [set() for _ in points]
    site = None
    for match in matches:
        _require(isinstance(match, dict) and _integer(match.get("index"), 0, len(points) - 1), "range index")
        index = match["index"]
        _require(not indices or indices[-1] < index, "range order")
        indices.append(index)
        point, hit = points[index], match.get("hit")
        operand = _point_stop(session, point, hit, op)["data_access"]
        instruction = hit["cs_ip"], operand["execution_bytes"]
        _require(site is None or site == instruction, "shared instruction")
        site = instruction

        # Equal spans must report the same reads and writes, even with
        # different filters. Other spans may have different local orders.
        span = point["linear"], point["length"]
        evidence = {k: hit.get(k) for k in ("reads", "writes", "first_read", "first_write")}
        _require(_same(counters.setdefault(span, evidence), evidence), "range counters")
        for transfer in (hit.get("first_read"), hit.get("first_write")):
            if transfer is None:
                continue
            start = transfer["linear"]
            for addr, pair in enumerate(zip(_bytes(transfer["before"]), _bytes(transfer["after"])), start):
                _require(snapshots.setdefault(addr, pair) == pair, "overlapping bytes")
            # If a witnessed operand also touches a different enabled
            # range with the right direction, that range cannot be absent.
            for i, other in enumerate(points):
                if start < other["linear"] + other["length"] and other["linear"] < start + transfer["width"]:
                    witnessed[i].add(transfer["access"])

        key = point["breakpoint_id"]
        if operand not in operands:
            operands.append(operand)
        ids[key] = [operands.index(operand)]
    for index, point in enumerate(points):
        expected = any(mode in point["access"] for mode in witnessed[index])
        _require((index in indices) == expected, "missing matching range")
        if expected:
            counts = counters[point["linear"], point["length"]]
            _require(all(counts["reads" if mode == "r" else "writes"] for mode in witnessed[index]),
                     "missing overlapping direction")
    return dict(kind="breakpoint", breakpoint_id=next(iter(ids)), breakpoint_ids=list(ids),
                data_access=operands[0], data_accesses=operands, matched_operand_indices=ids)


def _verify(session, initial, reply, status, raw, payload, point, *, extra_points=()):
    stop = status.get("stop")
    op, seq = reply.get("op"), status.get("stop_seq")
    _require(_integer(op, 1) and _integer(seq, initial["state_seq"] + 1)
             and "superseded_by" not in reply and reply.get("paused") is True
             and status.get("paused") is True and status.get("quiescent") is True and status.get("op") is None
             and _integer(status.get("input_queue"), 0, 0)
             and all(_integer(row.get(k)) and row[k] == seq for row in (reply, status, raw)
                     for k in ("state_seq", "stop_seq"))
             and all(status.get(k) == initial[k] for k in ("instance", "program", "current_psp", "cpu_mode"))
             and isinstance(stop, dict) and _same(stop, reply.get("stop")) and _integer(stop.get("op"), op, op)
             and _integer(stop.get("seq"), seq, seq) and stop.get("type") == "paused"
             and reply.get("cs_ip") == stop.get("cs_ip") == status.get("cs_ip")
             and _same(reply.get("registers"), stop.get("registers"))
             and _register_receipt(stop.get("registers"), raw, status), "stop identity")
    watch = stop.get("data_watch")
    _require(isinstance(watch, dict) and _same(reply.get("data_watch"), watch) and _integer(watch.get("op"), op, op)
             and _integer(watch.get("stop_seq_before"), initial["stop_seq"], initial["stop_seq"])
             and _integer(watch.get("icount_before"), initial["icount"], initial["icount"])
             and all(type(watch.get(k)) is type(payload[k]) and watch[k] == payload[k]
                     for k in ("linear", "length", "access", "max_steps"))
             and type(watch.get("until_ms")) is type(payload.get("until_ms"))
             and type(watch.get("rep_group")) is type(payload.get("rep_group"))
             and watch.get("rep_group") == payload.get("rep_group")
             and watch.get("until_ms") == payload.get("until_ms"), "request binding")
    if extra_points:
        expected = [_span(p) for p in extra_points]
        _require(_same(payload.get("also"), expected) and _same(watch.get("also"), expected)
                 and "hit" in watch and isinstance(watch.get("matches"), list), "range binding")
        matches = watch["matches"]
        _require(len(matches) <= len(extra_points) + 1 and (not matches or isinstance(matches[0], dict))
                 and _same(watch["hit"], matches[0].get("hit") if matches else None), "primary hit")
    else:
        _require("also" not in payload and "also" not in watch and "matches" not in watch, "unexpected ranges")
    steps = watch.get("steps")
    reason = stop.get("reason")
    attempts = watch.get("attempted_steps", steps)
    _require(_integer(steps, 0, payload["max_steps"]) and reason == reply.get("reason")
             and _integer(attempts, steps, min(payload["max_steps"], steps + int(reason == "data_interrupted")))
             and all(_integer(r.get("icount")) and r["icount"] == initial["icount"] + attempts
                     for r in (status, stop, reply)), "instruction count")
    hit = watch.get("hit")
    if extra_points:
        _require(bool(matches) == (reason == "data_access"), "match presence")
    if reason == "data_interrupted":
        _require(watch.get("verified") is False and hit is None and watch.get("interrupted"), "interruption")
        return reason, None, steps
    _require(watch.get("verified") is True and watch.get("interrupted") is None, "completion")
    if reason == "data_access":
        _require(steps > 0, "empty access")
        # Rust checks the first decoded instruction against the request
        # before dispatch. Later handlers may hit at a different site.
        if steps == 1:
            _require(isinstance(hit, dict) and hit.get("cs_ip") == payload["cs_ip"]
                     and _bytes(hit.get("bytes")) == bytes(payload["expected"]), "initial instruction")
        if extra_points:
            return "breakpoint", _multi_stop(session, (point, *extra_points), matches, op), steps
        return "breakpoint", _point_stop(session, point, hit, op), steps
    _require(hit is None, "unexpected hit")
    if reason == "data_limit":
        _require(steps == payload["max_steps"], "instruction deadline")
        return "instruction_budget", None, steps
    if reason == "time":
        _require("until_ms" in payload and session._guest_ns(status) // 1_000_000 >= payload["until_ms"],
                 "guest deadline")
        return "guest_time", None, steps
    _require(reason == "request", "stop reason")
    return "paused", None, steps


def run_range(session, initial, point, *, deadline, started, requested, guest_ms, fast_forward):
    points = tuple(session._access_points.values())
    if (not session._native_feature("run_data_range_v1") or not 1 <= len(points) <= 32
            or len(points) > 1 and not session._native_feature("run_data_multi_v1")
            or points[0] != point or len({p["breakpoint_id"] for p in points}) != len(points)
            or any(p["view"] != "native" or p["access"] not in ("r", "w", "rw")
                   or not _integer(p["max_steps"], 1, 10000) or p["max_steps"] != point["max_steps"]
                   or not _integer(p["length"], 1, 256) or not _integer(p["linear"], 0x500, 0xa0000 - p["length"])
                   for p in points)):
        raise ValueError("Expected negotiated native data ranges with one max_steps budget")
    if guest_ms is not None and not session.deterministic:
        raise ValueError("Native data guest deadlines require deterministic Rust-DOS")
    start = session._guest_ns(initial)
    before = observe(session)
    if not isolated(session, before, initial, data_range=True):
        raise UnqualifiedBoundary("Expected an isolated DOS instruction for a native data range")
    limit = min(requested, point["max_steps"]) if requested is not None else point["max_steps"]
    payload = dict(cs_ip=initial["cs_ip"], program=session.initial_stop["stop"]["program"],
                   stop_seq=initial["stop_seq"], expected=list(bytes.fromhex(before["ram_bytes"])),
                   linear=point["linear"], length=point["length"], access=point["access"], max_steps=limit)
    if len(points) > 1:
        payload["also"] = [_span(p) for p in points[1:]]
    if guest_ms is not None:
        payload["until_ms"] = start // 1_000_000 + guest_ms
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Native data range deadline expired before dispatch")
    accepted = False
    try:
        reply = session.probe.native_control("run_data", payload, if_state_seq=initial["state_seq"], timeout=remaining)
        accepted = True
        raw = session.probe.registers()
        status = session._raw_status()
        outcome, stop, steps = _verify(session, initial, reply, status, raw, payload, point, extra_points=points[1:])
        elapsed = session._guest_ns(status) - start
        final = session._raw_status()
        _require(elapsed >= 0 and session._guest_ns(final) == session._guest_ns(status)
                 and all(_same(final.get(k), status.get(k)) for k in
                 ("instance", "state_seq", "stop_seq", "icount", "paused", "stop", "program", "cs_ip",
                  "current_psp", "cpu_mode", "quiescent", "op", "input_queue")),
                 "final pause")
    except BaseException as error:
        if not accepted and isinstance(error, RustDOSEditConflict):
            try:
                current = session._raw_status()
                unchanged = isolated(session, before, current, data_range=True) and _same(current["stop"], initial["stop"])
            except BaseException as check:
                error.add_note(f"Could not verify refused range: {check}")
            else:
                if unchanged:
                    raise
        if not session.closed:
            session._close_after_error(error)
        raise
    if outcome == "instruction_budget" and requested == steps:
        outcome = "step"
    result = dict(run=session.run_id, backend=session.backend_name, outcome=outcome, state="paused", paused=True,
                  timed_out=False, guest_ms=guest_ms, requested_guest_ms=guest_ms,
                  guest_elapsed_ms=elapsed / 1_000_000, steps=steps, max_steps=point["max_steps"],
                  native_batches=1, batched_steps=steps, native_steps=steps,
                  host_elapsed_ms=round((time.monotonic() - started) * 1000, 3),
                  fast_forward_requested=fast_forward, fast_forward_effective=False,
                  status=status, hook_hits=[], stop_reason=stop, access_view="native", rep_restarts=[],
                  native_data_watch=status["stop"]["data_watch"])
    if stop:
        result["breakpoint_id"] = stop["breakpoint_id"]
    if requested is not None:
        result.update(completed=steps == requested, reason=outcome, requested_steps=requested)
    session._execution_event("step" if requested is not None else "run", result)
    return result
