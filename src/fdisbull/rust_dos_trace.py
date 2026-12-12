"""Counted native fetches with conservative DOS image and branch evidence."""

from collections import Counter
import json
import re

from iced_x86 import Decoder, FlowControl, OpKind

from .debug_semantics import contract
from .rust_dos_probe import RustDOSProbeError


def _v86_pc(entry):
    # Stock trace JSON omits CR0, PM and descriptor caches. A 16-bit selector
    # alone need not be a paragraph. Never extrapolate the stop's mode across
    # interrupts, calls or a mode switch.
    if entry.get("code32") is not False:
        return None
    for key, width in (("cs", 4), ("ip", 4), ("eip", 8), ("eflags", 8)):
        value = entry.get(key)
        if not isinstance(value, str) or not re.fullmatch(rf"[0-9a-fA-F]{{{width}}}", value):
            return None
    ip = int(entry["ip"], 16)
    if int(entry["eip"], 16) != ip or not int(entry["eflags"], 16) & 0x20000:
        return None
    return int(entry["cs"], 16), ip


def _branch(entry, following, instruction, cs):
    """Report the next native fetch only when the records are consecutive."""
    if (instruction.flow_control not in (FlowControl.CONDITIONAL_BRANCH, FlowControl.UNCONDITIONAL_BRANCH)
            or instruction.op0_kind != OpKind.NEAR_BRANCH16):
        return
    target = instruction.near_branch_target
    fallthrough = instruction.next_ip16
    branch = dict(target_ip=hex(target), next_fetch="unknown")
    entry["branch"] = branch
    if instruction.flow_control == FlowControl.CONDITIONAL_BRANCH:
        branch["fallthrough_ip"] = hex(fallthrough)
    if (not following or type(entry.get("icount")) is not int
            or following.get("icount") != entry["icount"] + 1):
        return
    pc = _v86_pc(following)
    if pc is None or pc[0] != cs:
        return
    branch["observed_ip"] = hex(pc[1])
    if "fallthrough_ip" in branch and target == fallthrough:
        return
    if pc[1] == target:
        branch["next_fetch"] = "target"
    elif "fallthrough_ip" in branch and pc[1] == fallthrough:
        branch["next_fetch"] = "fallthrough"


class RustDOSTraceMixin:
    def _project_trace_entry(self, entry, following):
        identity = dict(source_version=self.version["id"], context=None, runtime_address=None,
                        project_address=None)
        entry.update(identity=identity, project_address=None, project_segmented_address=None,
                     static_bytes_verified=False,
                     observation=dict(registers_stage="before-instruction",
                                      instruction_completed=None, evidence="native fetch"))
        pc = _v86_pc(entry)
        if pc is None:
            return "unqualified-mode-or-pc"
        cs, ip = pc
        address = dict(space="segmented", segment=entry["cs"], offset=entry["ip"])
        entry.update(cpu_mode="v86", code_bits=16, address=address)
        identity["runtime_address"] = address
        project_address = self.project_address(address)
        if project_address is None:
            return "outside-or-unmapped"
        try:
            observed = bytes.fromhex(entry.get("bytes", ""))
        except (TypeError, ValueError):
            return "invalid-bytes"
        if not 1 <= len(observed) <= 15 or ip + len(observed) > 0x10000:
            return "invalid-extent"
        instruction = Decoder(16, observed, ip=ip).decode()
        if instruction.is_invalid or instruction.len != len(observed):
            return "invalid-instruction"
        dos, shift = self._dos_mapping()
        index = int(project_address, 16) - dos["image_base"]
        if index + len(observed) > dos["module_size"] or not 0 <= cs - shift <= 0xFFFF:
            return "outside-or-unmapped"
        expected = self._expected_image()[index:index + len(observed)]
        entry.update(project_address=project_address,
                     project_segmented_address=f"{cs - shift:04x}:{ip:04x}",
                     execution_bytes=observed.hex(), expected_runtime_bytes=expected.hex(),
                     static_bytes_verified=observed == expected)
        identity.update(project_address=project_address, context=f"real:{cs - shift:04x}")
        _branch(entry, following, instruction, cs)
        return "verified" if observed == expected else "modified"

    def trace(self, name="trace.json", *, count=512, timeout_ms=10000, fast_forward=False):
        if type(count) is not int or not 1 <= count <= 10000:
            raise ValueError("count must be between 1 and 10000")
        if type(timeout_ms) is not int or not 1 <= timeout_ms <= 600000:
            raise ValueError("timeout_ms must be between 1 and 600000")
        if type(fast_forward) is not bool:
            raise ValueError("fast_forward must be boolean")
        from .external_files import _file_name
        _file_name(name)
        if self._raw_status().get("paused") is not True:
            raise ValueError("Pause the guest before tracing")
        # The native trace budget only stops recording. A counted step also
        # stops execution, so a short trace cannot run past its last event.
        self.probe.trace_start(count=count)
        try:
            step = self.step(count, timeout_ms=timeout_ms)
            raw = self.probe.trace_query(last_n=count)
        finally:
            if not self.closed:
                with self.probe.request_budget(None):
                    self.probe.trace_stop(timeout=2.0)
        events = raw.get("entries") if isinstance(raw, dict) else None
        if (not isinstance(events, list) or len(events) > count
                or any(not isinstance(entry, dict) for entry in events)):
            raise RustDOSProbeError("Rust-DOS returned invalid trace entries")
        complete = (len(events) == count and raw.get("count", len(events)) == len(events)
                    and not raw.get("truncated") and not raw.get("dropped"))
        counts = Counter()
        for index, entry in enumerate(events):
            following = events[index + 1] if index + 1 < len(events) else None
            entry["projection"] = self._project_trace_entry(entry, following)
            counts[entry["projection"]] += 1
        result = {"version": self.version["id"], "observation_contract": contract("rust-dos"),
                  "projection_counts": counts, "native_trace": {k: v for k, v in raw.items() if k != "entries"},
                  "run": self.run_id, "backend": "rust-dos",
                  "requested_count": count, "complete": complete,
                  "truncated": raw.get("truncated"), "dropped": raw.get("dropped"),
                  "fast_forward_requested": fast_forward, "fast_forward_effective": False,
                  "events": events, "execution": step}
        data = json.dumps(result, separators=(",", ":")).encode("utf-8")
        return self._artifact(name, "trace", data,
                              {"event_count": len(events), "projection_counts": dict(counts),
                               "complete": result["complete"], "run": self.run_id})
