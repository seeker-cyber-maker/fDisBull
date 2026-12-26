"""Timed VGA latches and operation-bound controller deliveries."""

from copy import deepcopy

from .rust_dos_probe import RustDOSProbeError


def _counter(value):
    return type(value) is int and 0 <= value < 2**64


def latch(status):
    row = status.get("display_latch")
    names = ("seq", "edge_ns", "observed_ns", "retraces_crossed", "frames_drawn")
    if (not isinstance(row, dict) or not all(_counter(row.get(k)) for k in names)
            or (row["seq"] == 0 and any(row[k] for k in names))
            or (row["seq"] > 0 and row["retraces_crossed"] < 1)
            or not row["edge_ns"] <= row["observed_ns"] <= status["activity"]["emulated_ns"]
            or row["frames_drawn"] > status["activity"]["frames_drawn"]):
        raise RustDOSProbeError("Invalid VGA latch observation")
    return row


def check_retrace(session, initial, status):
    start, end = latch(initial), latch(status)
    stop = status["stop"]
    report = stop.get("retrace")
    single = end["seq"] == start["seq"] + 1 and end["retraces_crossed"] == 1
    if (status["deterministic"].get("retrace_from", False) is not None
            or not isinstance(report, dict) or report.get("single") is not single
            or report.get("from") != start or report.get("to") != end
            or any(not _counter(report[key].get(k)) for key in ("from", "to")
                   for k in ("seq", "edge_ns", "observed_ns", "retraces_crossed", "frames_drawn"))
            or end["seq"] < start["seq"]
            or (end["seq"] == start["seq"] and end != start)
            or (end["seq"] > start["seq"] and end["edge_ns"] <= start["edge_ns"])):
        raise RustDOSProbeError("Inconsistent VGA retrace stop")
    if stop["reason"] == "retrace":
        if end["observed_ns"] < session._guest_ns(initial):
            raise RustDOSProbeError("VGA latch predates the resume")
        if not single:
            session._interrupt_draw(status, "VGA latch skipped or coalesced retraces")


def tap_eligible(session, batch):
    """Only opt in for one complete ordinary tap on the retrace path."""
    return (getattr(session, "_retrace_sampling", False) and len(batch) == 2
            and session._native_feature("frame_tap_v1")
            and batch[0]["action"] == "down" and batch[1]["action"] == "up"
            and batch[0]["key"] == batch[1]["key"]
            and batch[0]["key"].lower() not in {"ctrl", "lctrl", "rctrl", "alt", "lalt", "ralt",
                                                  "shift", "lshift", "rshift"})


def tap_receipt(status, native, op, delivered, owner):
    """Evidence of controller insertion, never a claim that guest code consumed a key."""
    record = native.get("end") if delivered else status.get("frame_input")
    edges = record.get("frame_edges") if isinstance(record, dict) else None
    if (not isinstance(edges, list) or len(edges) not in ((2,) if delivered else (0, 1))
            or type(record.get("frame_input_op")) is not int or record["frame_input_op"] != op
            or record.get("frame_start_requested") is not True
            or record.get("frame_input_verified") is not delivered):
        raise RustDOSProbeError("Unconfirmed frame tap operation")
    # A paired operation consumes its End together with its release.
    # An empty queue cannot still have a pending frame tap. An earlier
    # sample's down edge must survive in the final journal record.
    prior = owner.get("observed_edges", [])
    if (not _counter(status.get("input_queue")) or status["input_queue"] != 2 - len(edges)
            or (delivered and status.get("frame_input") is not None) or edges[:len(prior)] != prior):
        raise RustDOSProbeError("Inconsistent frame tap progress")
    activity = status["activity"]
    previous = None
    for index, edge in enumerate(edges):
        if (not isinstance(edge, dict) or edge.get("pressed") is not (index == 0)
                or edge.get("source") not in (("frame_start", "tick") if index == 0 else ("tick",))
                or not all(_counter(edge.get(k)) for k in ("emu_ns", "tick", "icount", "frames_drawn",
                                                              "kbc_before", "kbc_after", "control_op"))
                or not owner["emu_ns"] <= edge["emu_ns"] <= activity["emulated_ns"]
                or not owner["icount"] <= edge["icount"] <= status["icount"]
                or not owner["frames_drawn"] <= edge["frames_drawn"] <= activity["frames_drawn"]
                or edge["tick"] != edge["emu_ns"] // 10_000_000 or edge["control_op"] == 0
                or edge["kbc_after"] - edge["kbc_before"] not in (1, 2)
                or not isinstance(edge.get("cs_ip"), str) or not edge["cs_ip"]
                or not isinstance(edge.get("cpu_mode"), str) or not edge["cpu_mode"]):
            raise RustDOSProbeError("Invalid frame tap edge")
        # A tap can outlast the latch. Check each tick against the
        # specific guarded resume in which the controller accepted it.
        window = owner["controls"].get(edge["control_op"])
        if (window is None or not window[0] <= edge["emu_ns"] <= window[1]
                or not window[2] <= edge["icount"] <= window[3]
                or (edge["source"] == "tick" and edge["tick"] <= window[0] // 10_000_000)):
            raise RustDOSProbeError("Unbound frame tap control")
        if edge["source"] == "frame_start" and (
                edge["emu_ns"] != owner["emu_ns"] or edge["icount"] != owner["icount"]
                or edge["cs_ip"] != owner["cs_ip"] or edge["kbc_before"] != 0
                or edge["frames_drawn"] != owner["frames_drawn"] or edge["cpu_mode"] != owner["cpu_mode"]
                or edge["control_op"] != owner["resume"]):
            raise RustDOSProbeError("Frame tap was not inserted at its guarded start")
        if previous and (edge["tick"] <= previous["tick"] or edge["icount"] < previous["icount"]
                         or edge["frames_drawn"] < previous["frames_drawn"]):
            raise RustDOSProbeError("Frame tap edge order changed")
        previous = edge
    if delivered:
        down, up = edges
        if (record.get("type") != "input_delivered" or not _counter(record.get("cause"))
                or record["cause"] != op or not _counter(record.get("op"))
                or record["op"] != up["control_op"] or not _counter(record.get("icount"))
                or record["icount"] != up["icount"] or not _counter(record.get("emu_ns"))
                or record["emu_ns"] != up["emu_ns"]
                or up["kbc_after"] - up["kbc_before"] != down["kbc_after"] - down["kbc_before"]):
            raise RustDOSProbeError("Frame tap release differs from its journal or make code")
    owner["observed_edges"] = deepcopy(edges)
    return dict(frame_edges=deepcopy(edges), frame_input_verified=delivered,
                frame_start_requested=True, delivery_stage="keyboard_controller")
