"""Bounded transition logs with separate, searchable native fetch intervals."""

import json
import time

from iced_x86 import Decoder

from .rust_dos_boundary import UnqualifiedBoundary, _registers, advance
from .rust_dos_probe import RustDOSProbeError
from .rust_dos_trace import trace_mapping


SEMANTICS = "rust-dos-layered-transitions"


def _native(session, before, deadline):
    remaining = int((deadline - time.monotonic()) * 1000)
    if remaining < 1:
        raise TimeoutError("Layer trace deadline expired before step")
    step = advance(session, before, timeout_ms=remaining, capture_page=True)
    status = session._raw_status()
    if (status.get("paused") is not True or
            any(status.get(k) != step.get(k) for k in ("state_seq", "stop_seq", "icount", "cs_ip"))):
        raise RustDOSProbeError("Layer trace native stop changed before observation")
    if step.get("reason") != "step":
        return status, step, None, None
    page = step.pop("trace_page")
    if (page.get("state_seq") != status.get("state_seq")
            or any(type(page.get(k)) is not int for k in ("state_seq", "stop_seq", "next"))):
        raise UnqualifiedBoundary("Native layer trace page changed before observation")
    # Server-side step registers supply the change list. Confirm the
    # entire stopped endpoint before recording it or substituting there.
    stopped = session.probe.registers()
    after = _registers(stopped)
    if (any(stopped.get(k) != status[k] for k in ("state_seq", "stop_seq"))
            or not isinstance(step.get("registers"), dict) or _registers(step["registers"]) != after):
        raise UnqualifiedBoundary("Layer trace native endpoint differs from stopped CPU")
    changes = {k: v for k, v in after.items() if v != before["registers"][k]}
    return status, step, page, changes


def _capture(session, count, deadline):
    status = session._access_admit(view="layered")
    events, groups = [], []
    last = None
    interrupted = None
    for index in range(count):
        try:
            before = session._access_boundary("layered")
        except UnqualifiedBoundary:
            # A verified INT or far transfer may leave the module. Preserve
            # the checked prefix but do not project the handler into it.
            current = session._raw_status()
            if (not events or current.get("paused") is not True or any(
                    current[k] != status[k] for k in ("state_seq", "stop_seq", "icount", "program", "cs_ip"))):
                raise
            interrupted = "unqualified_boundary"
            break
        if any(status[k] != before[k] for k in ("state_seq", "stop_seq", "icount", "program")):
            raise UnqualifiedBoundary("Paused layer trace boundary changed")
        if time.monotonic() >= deadline:
            raise TimeoutError("Layer trace deadline expired before transition")
        native = before["ram_bytes"] == before["execution_bytes"]
        event = {k: before[k] for k in ("registers", "address", "cpu_mode", "code_bits", "icount",
                                         "project_address", "execution_bytes", "ram_bytes", "static_bytes_verified")}
        data = bytes.fromhex(before["execution_bytes"])
        event.update(index=index, native_fetch=native,
                     instruction=str(Decoder(16, data, ip=before["registers"]["eip"]).decode()))
        if native:
            status, step, page, changes = _native(session, before, deadline)
            if page is None:
                interrupted = step.get("reason") or "unqualified"
                break
            if last is None:
                last = dict(first_event=index, entries=[])
                groups.append(last)
            elif page["next"] != last["page"]["next"] + 1:
                raise UnqualifiedBoundary("Gap in a native layer trace interval")
            last["entries"].extend(page["entries"])
            last.update(page=page, step=step)
            event.update(native_trace_index=len(groups) - 1, native_event_index=len(last["entries"]) - 1)
        else:
            # No native branch edge can cross a substitution, even if the
            # instruction counter happens to be consecutive on its two sides.
            last = None
            status, change = session._apply_substitution(before, deadline=deadline)
            changes = {k: v for k, v in change["changes"].items() if v != before["registers"][k]}
            event["substitution"] = change
            # A guarded fetch has its own journal receipt, no trace page.
            native = event["native_fetch"] = change["native_fetch"]
        event.update(register_changes=changes, next_cs_ip=status["cs_ip"],
                     observation=dict(instruction_completed=None, native_fetch=native,
                                      registers_stage="before-instruction" if native else "before-paused-substitution",
                                      evidence=("guarded interpreter fetch" if native and "substitution" in event
                                                else "native fetch" if native else "checked paused substitution")))
        events.append(event)
    if interrupted is None and getattr(session, "_layers", None):
        session._checked_layer_snapshot()
    return events, groups, interrupted, status


def trace_layers(session, name, count, deadline, fast_forward):
    if not getattr(session, "_history", False) or count > 128:
        raise ValueError("Layered tracing requires a live project and 1..128 transitions")
    events, groups, interrupted, status = _capture(session, count, deadline)
    intervals = []
    # Publish the index and every searchable interval in the same transaction.
    with session.project.transaction(True):
        for part in groups:
            length = len(part["entries"])
            raw = dict(part["page"], count=length, entries=part["entries"], collection="layer-native-interval")
            trace = session._store_trace(f"layer-native-{part['first_event']}.json", length, part["step"], raw)
            intervals.append(dict(first_event=part["first_event"], count=length, artifact=trace["artifact"],
                                  sha256=trace["sha256"]))
        traced = sum(part["count"] for part in intervals)
        fetched = sum(e["native_fetch"] for e in events if "substitution" in e)
        summary = dict(complete=len(events) == count, requested_count=count, event_count=len(events),
                       trace_semantics=SEMANTICS, native_steps=traced + fetched, substitutions=len(events) - traced,
                       native_fetch_overlay=bool(fetched), native_fetch_steps=fetched,
                       native_traces=intervals, interrupted=interrupted)
        active = list(getattr(session, "_layers", []))
        document = dict(summary, format="fdisbull-rust-dos-layer-trace-1", run=session.run_id,
                        version=session.version["id"], backend="rust-dos", mapping=trace_mapping(session.metadata),
                        active_layers=active, layer_hashes={i: session.project.debug_layer_info(i)["sha256"] for i in active},
                        events=events,
                        endpoint=dict(cs_ip=status["cs_ip"], icount=status["icount"],
                                      state_seq=status["state_seq"], stop_seq=status["stop_seq"]),
                        fast_forward_requested=fast_forward, fast_forward_effective=False)
        data = json.dumps(document, separators=(",", ":")).encode("utf-8")
        return session._artifact(name, "layer-trace", data, summary)
