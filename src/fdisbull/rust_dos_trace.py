"""Counted native fetches with conservative DOS image and branch evidence."""

from collections import Counter
import json
import re
import time

from iced_x86 import Decoder, FlowControl, OpKind

from .debug_semantics import before_last_window, contract
from .memory_search_runtime import _locked
from .operation_budget import request_deadline
from .rust_dos_probe import RustDOSProbeError


def _real_snapshot(status, raw):
    """Preserve the evidence missing from the server's per-fetch trace JSON."""
    from .rust_dos_boundary import _registers

    if (status.get("cpu_mode") != "real" or status.get("paused") is not True
            or any(type(status.get(k)) is not int or raw.get(k) != status[k]
                   for k in ("state_seq", "stop_seq"))):
        raise RustDOSProbeError("Real-mode registers belong to a different stop")
    system = raw["system"]
    code = system["segments"]["cs"]
    return dict(registers=_registers(raw), icount=status["icount"], state_seq=status["state_seq"],
                stop_seq=status["stop_seq"], cr0=raw["cr0"], mode=system["mode"],
                code32=system["code32"], base=code["base"], limit=code["limit"])


def _protected_snapshot(status, raw):
    """Observe PE, VM, CS and paging at the paused boundary before one native fetch."""
    from .rust_dos_boundary import _registers

    try:
        system = raw["system"]
        code = system["segments"]["cs"]
        if (status.get("paused") is not True or status.get("cpu_mode") != "protected"
                or any(type(raw.get(k)) is not int or raw[k] != status[k]
                       for k in ("state_seq", "stop_seq"))):
            raise ValueError("Different protected stop")
        snapshot = dict(registers=_registers(raw), icount=status["icount"], cs_ip=status["cs_ip"],
                        state_seq=status["state_seq"], stop_seq=status["stop_seq"], mode=system["mode"],
                        code32=system["code32"], cpl=system["cpl"], cr0=raw["cr0"],
                        cr3=system["cr3"], cr4=system["cr4"],
                        cs={key: code[key] for key in ("selector", "attr", "base", "limit")})
        _protected_context(snapshot, dict(raw, code32=system["code32"], icount=status["icount"]))
        return snapshot
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise RustDOSProbeError("Unverified protected-mode stop or system registers") from exc


def _protected_context(snapshot, entry):
    """Bind the full fetch PC and registers to one independently observed protected stop."""
    from .rust_dos_boundary import _registers

    regs = _registers(entry)
    pc = regs["eip"]
    width = 8 if pc > 0xffff else 4
    code = {k: _native_hex(snapshot["cs"], k, n)
            for k, n in (("selector", 4), ("attr", 4), ("base", 8), ("limit", 8))}
    cr0 = _native_hex(snapshot, "cr0", 8)
    # PE may be set before the first far jump reloads the old 16-bit CS
    # cache. Never turn that transient selector into a DOS paragraph.
    if (snapshot.get("mode") != "protected" or not cr0 & 1 or regs["eflags"] & 0x20000
            or type(snapshot.get("cpl")) is not int or not 0 <= snapshot["cpl"] <= 3
            or any(type(snapshot.get(k)) is not int or snapshot[k] < 0
                   for k in ("state_seq", "stop_seq", "icount"))
            or snapshot.get("cs_ip") != f'{regs["cs"]:04X}:{pc:0{width}X}'
            or snapshot.get("code32") is not bool(code["attr"] & 0x4000)
            or entry.get("code32") is not snapshot["code32"] or code["selector"] != regs["cs"]
            or _native_hex(entry, "ip", 4) != pc & 0xffff or pc > code["limit"]
            or type(entry.get("icount")) is not int or entry["icount"] != snapshot["icount"]
            or snapshot.get("registers") != regs or any(type(v) is not int for v in snapshot["registers"].values())
            or entry.get("real_boundary") is not None):
        raise ValueError("Protected trace projection differs from the paired stop")
    return dict(cpu_mode="protected", code_bits=32 if snapshot["code32"] else 16, cpl=snapshot["cpl"],
                paging_enabled=bool(cr0 & 0x80000000), cr0=cr0, cr3=_native_hex(snapshot, "cr3", 8),
                cr4=_native_hex(snapshot, "cr4", 8), cs=code)


def _qualified_real(entry):
    # In particular a cleared VM bit alone does not establish real mode.
    from .rust_dos_boundary import _registers

    snapshot = entry.get("real_boundary")
    if not isinstance(snapshot, dict):
        return False
    return (snapshot.get("mode") == "real" and snapshot.get("code32") is False
            and all(type(snapshot.get(k)) is int for k in ("state_seq", "stop_seq"))
            and type(snapshot.get("icount")) is int and snapshot["icount"] == entry.get("icount")
            and not _native_hex(snapshot, "cr0", 8) & 0x80000001
            and _native_hex(snapshot, "base", 8) == _native_hex(entry, "cs", 4) * 16
            and _native_hex(snapshot, "limit", 8) == 0xffff
            and snapshot.get("registers") == _registers(entry))


def _dos_pc(entry):
    # Never extrapolate the launch mode across interrupts or mode switches.
    if entry.get("protected_boundary") is not None or entry.get("code32") is not False:
        return None
    for key, width in (("cs", 4), ("ip", 4), ("eip", 8), ("eflags", 8)):
        value = entry.get(key)
        if not isinstance(value, str) or not re.fullmatch(rf"[0-9a-fA-F]{{{width}}}", value):
            return None
    ip = int(entry["ip"], 16)
    if int(entry["eip"], 16) != ip:
        return None
    if not int(entry["eflags"], 16) & 0x20000 and not _qualified_real(entry):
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
    pc = _dos_pc(following)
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
        if entry.get("protected_boundary") is not None:
            try:
                context = _protected_context(entry["protected_boundary"], entry)
                code = bytes.fromhex(entry["bytes"])
                bits = context["code_bits"]
                ip = _native_hex(entry, "eip", 8)
                ins = Decoder(bits, code, ip=ip).decode()
                if not 1 <= len(code) <= 15 or ins.is_invalid or ins.len != len(code) or (
                        ip + len(code) - 1 > context["cs"]["limit"]):
                    raise ValueError("Invalid protected fetch extent")
            except (KeyError, TypeError, ValueError, AttributeError) as exc:
                raise RustDOSProbeError("Protected trace projection differs from native evidence") from exc
            address = dict(space="segmented", segment=entry["cs"], offset=entry["eip"])
            entry.update(address=address, address_context=context, cpu_mode="protected",
                         code_bits=bits, execution_bytes=code.hex())
            identity["runtime_address"] = address
            return "protected-unmapped"
        pc = _dos_pc(entry)
        if pc is None:
            return "unqualified-mode-or-pc"
        cs, ip = pc
        address = dict(space="segmented", segment=entry["cs"], offset=entry["ip"])
        mode = "v86" if int(entry["eflags"], 16) & 0x20000 else "real"
        entry.update(cpu_mode=mode, code_bits=16, address=address)
        identity["runtime_address"] = address
        project_address = self._project_dos_address(address)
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

    @_locked
    def trace(self, name="trace.json", *, count=512, timeout_ms=10000, fast_forward=False, view="native"):
        self._require_native_execution()
        self._require_no_ranges()
        if view not in ("native", "layered", "before-last"):
            raise ValueError("Rust-DOS trace view must be native, before-last or layered")
        if view != "layered":
            self._require_direct_fetch()
        if type(count) is not int or not 1 <= count <= 10000:
            raise ValueError("count must be between 1 and 10000")
        if type(timeout_ms) is not int or not 1 <= timeout_ms <= 600000:
            raise ValueError("timeout_ms must be between 1 and 600000")
        if type(fast_forward) is not bool:
            raise ValueError("fast_forward must be boolean")
        from .external_files import _file_name
        _file_name(name)
        if (getattr(self, "_cpu_delta_history", None) or {}).get("frozen"):
            raise ValueError("CPU delta partial state is frozen, trace refused")
        deadline = request_deadline(self, timeout_ms)
        if self.probe._request_deadline is not None:
            deadline = min(deadline, self.probe._request_deadline)
        with self.probe.request_budget(deadline):
            if view == "layered":
                from .rust_dos_layer_trace import trace_layers
                return trace_layers(self, name, count, deadline, fast_forward)
            prefix = count - 1 if view == "before-last" else count
            if not prefix:
                step, raw = self._empty_trace_prefix()
            elif getattr(self, "real_mode", False) or self._raw_status().get("cpu_mode") == "protected":
                step, raw = self._record_stopped_fetches(prefix, deadline)
            else:
                step, raw = self._record_fetches(prefix, deadline)
            pending = self._pending_instruction(step, raw, prefix) if view == "before-last" else None
        return self._store_trace(name, prefix, step, raw, fast_forward, pending=pending, view=view)

    def _empty_trace_prefix(self):
        """A one-position DOSBox window only observes the current stop."""
        status = self._raw_status()
        self._check_program(status)
        trace = status.get("trace") or {}
        total = trace.get("total_recorded")
        if (status.get("paused") is not True or trace.get("enabled") is not False
                or trace.get("active") is not False or type(total) is not int or total < 0
                or any(type(status.get(k)) is not int or status[k] < 0 for k in ("state_seq", "stop_seq", "icount"))):
            raise RustDOSProbeError("Existing native trace or unverified paused state")
        step = {k: status[k] for k in ("state_seq", "stop_seq", "icount", "cs_ip", "paused")}
        return step, dict(entries=[], count=0, next=total, dropped=0, truncated=False, collection="pause-only",
                          state_seq=step["state_seq"], stop_seq=step["stop_seq"])

    def _pending_instruction(self, step, raw, prefix):
        from .rust_dos_boundary import UnqualifiedBoundary, _registers, observe

        # A counted Rust-DOS trace stops recording after a fetch. To leave
        # the final instruction pending, request one fewer fetch and qualify
        # the stopped PC separately. Never infer a branch into this pause.
        if ((prefix and step.get("reason") != "step") or raw.get("count") != prefix
                or raw.get("truncated") is not False or type(raw.get("dropped")) is not int or raw["dropped"] != 0):
            return None
        try:
            current = observe(self)
        except UnqualifiedBoundary:
            return None
        if (step.get("paused") is not True
                or any(type(step.get(k)) is not int or step[k] != current[k]
                       for k in ("icount", "state_seq", "stop_seq"))
                or step.get("cs_ip") != f'{current["registers"]["cs"]:04X}:{current["registers"]["eip"]:04X}'
                or (prefix and (not isinstance(step.get("registers"), dict)
                                or _registers(step["registers"]) != current["registers"]))):
            raise RustDOSProbeError("Pending instruction belongs to a different stopped CPU")
        if prefix:
            rows = raw.get("entries")
            if (not isinstance(rows, list) or len(rows) != prefix or any(
                    not isinstance(row, dict) or type(row.get("icount")) is not int
                    or row["icount"] != current["icount"] - prefix + i for i, row in enumerate(rows))):
                raise RustDOSProbeError("Nonconsecutive native trace before pending instruction")
        return dict(current, native_fetch=False)

    def _record_stopped_fetches(self, count, deadline):
        """Join individually guarded pages while preserving a single request deadline."""
        entries = []
        step = None
        next_sequence = None
        for _ in range(count):
            step, page = self._record_fetches(1, deadline, previous=step)
            if (type(page.get("dropped")) is not int or type(page.get("truncated")) is not bool
                    or not isinstance(page.get("entries"), list)
                    or page["count"] != len(page["entries"]) or page["count"] > 1
                    or (next_sequence is not None and page["next"] != next_sequence + page["count"])
                    or any(page.get(k) != step.get(k) for k in ("state_seq", "stop_seq"))):
                raise RustDOSProbeError("Invalid native single-step trace page")
            next_sequence = page["next"]
            entries.extend(page["entries"])
            if (page["dropped"] or page["truncated"] or not page["count"]
                    or step.get("reason") != "step"):
                break
        return step, dict(page, entries=entries, count=len(entries), collection="single-step-pages")

    def _record_fetches(self, count, deadline, *, previous=None):
        status = self._raw_status()
        self._check_program(status)
        trace = status.get("trace") or {}
        total = trace.get("total_recorded")
        if status.get("paused") is not True:
            raise ValueError("Pause the guest before tracing")
        if (trace.get("enabled") is not False or trace.get("active") is not False
                or type(total) is not int or total < 0
                or any(type(status.get(k)) is not int for k in ("state_seq", "stop_seq"))):
            raise RustDOSProbeError("Existing native trace or unverified paused state")
        if previous and any(previous.get(k) != status.get(k) for k in ("state_seq", "stop_seq", "icount")):
            raise RustDOSProbeError("Paused stop changed between native trace pages")
        boundary = protected = None
        if status.get("cpu_mode") == "protected":
            if count != 1:
                raise RustDOSProbeError("Protected traces require individual paused boundaries")
            protected = _protected_snapshot(status, self.probe.registers())
        elif getattr(self, "real_mode", False) and status.get("cpu_mode") == "real":
            boundary = _real_snapshot(status, self.probe.registers())
        # A counted trace stops recording only. Guard both arm and counted
        # execution against the same paused state. Even a lost arm reply may
        # have enabled the recorder, so cleanup covers the entire transaction.
        error = None
        try:
            arm = self.probe._json_request("POST", "/api/trace", {"count": count, "clear": True},
                                           timeout=10.0, if_state_seq=status["state_seq"])
            if (arm.get("enabled") is not True or arm.get("active") is not True
                    or arm.get("entries") != 0 or arm.get("remaining") != count
                    or arm.get("total_recorded") != total
                    or any(arm.get(k) != status[k] for k in ("state_seq", "stop_seq"))):
                raise RustDOSProbeError("Rust-DOS did not confirm the trace arm at the requested stop")
            remaining = int((deadline - time.monotonic()) * 1000)
            if remaining < 1:
                raise TimeoutError("Rust-DOS trace deadline expired before step")
            step = self._step_native(count, timeout_ms=remaining, if_state_seq=status["state_seq"])
            raw = self.probe.trace_query(last_n=count)
        except BaseException as exc:
            error = exc
            raise
        finally:
            if not self.closed:
                try:
                    with self.probe.request_budget(None):
                        stop = self.probe.trace_stop(timeout=2.0)
                    if stop.get("enabled") is not False or stop.get("active") is not False:
                        raise RustDOSProbeError("Rust-DOS did not confirm trace cancellation")
                except BaseException as cleanup:
                    self._close_after_error(cleanup)
                    if error is None:
                        raise
                    error.add_note(f"Trace cancellation failed: {cleanup}")
        if (self.closed or stop.get("entries") != raw.get("count")
                or stop.get("total_recorded") != raw.get("next")
                or type(raw.get("count")) is not int or raw.get("next") != total + raw["count"]
                or any(stop.get(k) != step.get(k) for k in ("state_seq", "stop_seq"))):
            raise RustDOSProbeError("Rust-DOS returned invalid trace counts or a different stop")
        # Only the adapter can attach a paired stopped register snapshot.
        if not isinstance(raw.get("entries"), list):
            raise RustDOSProbeError("Rust-DOS returned invalid trace entries")
        for entry in raw["entries"]:
            if not isinstance(entry, dict):
                raise RustDOSProbeError("Rust-DOS returned invalid trace entries")
            for key in ("real_boundary", "protected_boundary", "cpu_mode", "code_bits", "address",
                        "address_context", "execution_bytes", "expected_runtime_bytes", "branch"):
                entry.pop(key, None)
        if protected and raw["entries"]:
            if (step.get("reason") == "step" and (type(step.get("icount")) is not int
                    or step["icount"] != protected["icount"] + 1)):
                raise RustDOSProbeError("Protected trace step does not follow its paused boundary")
            fetch = raw["entries"][0]
            try:
                _protected_context(protected, fetch)
            except (KeyError, TypeError, ValueError, AttributeError) as exc:
                raise RustDOSProbeError("Protected native fetch differs from the paused boundary") from exc
            fetch["protected_boundary"] = protected
        if boundary and raw.get("entries"):
            raw["entries"][0]["real_boundary"] = boundary
        return step, raw

    def _store_trace(self, name, count, step, raw, fast_forward=False, *, pending=None, view="native"):
        events = raw.get("entries") if isinstance(raw, dict) else None
        if (not isinstance(events, list) or len(events) > count
                or any(not isinstance(entry, dict) for entry in events)):
            raise RustDOSProbeError("Rust-DOS returned invalid trace entries")
        # Single-step rewind captures also pass through this publication gate.
        if (type(raw.get("count")) is not int or raw["count"] != len(events)
                or type(raw.get("next")) is not int or raw["next"] < len(events)
                or any(type(step.get(k)) is not int or type(raw.get(k)) is not int or raw[k] != step[k]
                       for k in ("state_seq", "stop_seq"))):
            raise RustDOSProbeError("Rust-DOS returned invalid trace counts or a different stop")
        complete = len(events) == count and raw.get("truncated") is False and raw.get("dropped") == 0
        counts = Counter()
        for index, entry in enumerate(events):
            following = events[index + 1] if index + 1 < len(events) else None
            if entry.get("protected_boundary") is not None and raw.get("collection") != "single-step-pages":
                raise RustDOSProbeError("Unpaired protected trace boundary")
            entry["projection"] = self._project_trace_entry(entry, following)
            counts[entry["projection"]] += 1
        result = {"mapping": trace_mapping(self.metadata),
                  "version": self.version["id"], "observation_contract": contract(
                      "rust-dos", deterministic=self.metadata.get("deterministic", False)),
                  "projection_counts": counts, "native_trace": {k: v for k, v in raw.items() if k != "entries"},
                  "run": self.run_id, "backend": "rust-dos",
                  "requested_count": count, "complete": complete,
                  "truncated": raw.get("truncated"), "dropped": raw.get("dropped"),
                  "fast_forward_requested": fast_forward, "fast_forward_effective": False,
                  "events": events, "execution": step}
        metadata = {"event_count": len(events), "projection_counts": dict(counts), "run": self.run_id}
        if view == "before-last":
            window = before_last_window(count + 1, len(events), pending, source="paused DOS instruction boundary")
            result.update(trace_window=window, pending=pending, complete=complete and window["complete"])
            metadata["trace_window"] = window
            if not count:
                result["execution"] = None
        metadata["complete"] = result["complete"]
        data = json.dumps(result, separators=(",", ":")).encode("utf-8")
        return self._artifact(name, "trace", data, metadata)


def trace_mapping(metadata):
    """Retain launch identity without host paths or unrelated capabilities."""
    return {key: metadata.get(key) for key in (
        "backend", "source_sha256", "version_sha256", "emulator_sha256",
        "runtime_profile", "target", "initial_stop")}


def _native_hex(entry, name, digits):
    value = entry.get(name)
    if not isinstance(value, str) or not re.fullmatch(rf"[0-9a-fA-F]{{{digits}}}", value):
        raise ValueError(f"Invalid native Rust-DOS trace register {name}")
    return int(value, 16)


def _known_trace_contract(record, profile):
    """Accept exact historical descriptions without upgrading the original evidence."""
    if not isinstance(record, dict) or type(record.get("native_hooks_available")) is not bool:
        return False
    timed = profile.startswith("rust-dos-deterministic-")
    current = contract("rust-dos", deterministic=timed)
    if record == current:
        return True
    # Earlier versions recorded debugger capabilities alongside the fetch
    # contract. These releases had the same per-fetch evidence requirements.
    legacy = {k: v for k, v in current.items() if k not in ("layered_access", "rep_restart")}
    legacy["instruction_access_stage"] = "checked scalar operand, native fetch and post-step readback"
    if timed:
        legacy["timing"] = "native guest millisecond boundaries, measured elapsed time, no acceleration"
    if record == legacy:
        return True
    legacy.pop("hook_dispatch")
    legacy.pop("instruction_access_stage")
    legacy["native_hooks_available"] = False
    return record == legacy


def event_document(project, document, mapping):
    """Rebuild event-search input from owned native evidence, never the labels."""
    from .rust_dos_image import RustDOSImageMixin

    class RetainedImage(RustDOSImageMixin, RustDOSTraceMixin):
        pass

    profile = mapping.get("runtime_profile")
    entry = mapping.get("initial_stop")
    pc = entry.get("cs_ip") if isinstance(entry, dict) else None
    if (project.meta["format"] not in ("COM", "MZ")
            or profile not in ("rust-dos-debug-v1", "rust-dos-deterministic-v1",
                               "rust-dos-debug-v1-real", "rust-dos-deterministic-v1-real")
            or not isinstance(pc, str) or not re.fullmatch(r"[0-9a-fA-F]{4}:[0-9a-fA-F]{4}", pc)
            or document.get("backend") != "rust-dos"
            or not _known_trace_contract(document.get("observation_contract"), profile)):
        raise ValueError("Rust-DOS event search requires an owned DOS program entry and trace contract")
    image = RetainedImage()
    image.project = project
    image.version = project.version(document["version"])
    image._entry_registers = dict(cs=pc[:4], ip=pc[5:])
    dos, shift = image._dos_mapping()
    mapping = dict(mapping, static_load_segment=dos["load_segment"],
                   runtime_load_segment=dos["load_segment"] + shift)
    entries = document.get("events")
    native = document.get("native_trace")
    if (not isinstance(native, dict) or not isinstance(entries, list)
            or len(entries) > 10000 or any(not isinstance(e, dict) for e in entries)
            or native.get("count") != len(entries)):
        raise ValueError("Invalid Rust-DOS native trace window")
    events = []
    for index, raw in enumerate(entries):
        following = entries[index + 1] if index + 1 < len(entries) else None
        # Recompute from per-fetch registers and bytes, including loader fixups.
        fetch = {key: raw.get(key) for key in (
            "cs", "ip", "eip", "code32", "eflags", "bytes", "icount", "real_boundary", "protected_boundary",
            "eax", "ebx", "ecx", "edx", "esi", "edi", "ebp", "esp", "ds", "es", "ss", "fs", "gs")}
        projection = image._project_trace_entry(fetch, following)
        if projection == "protected-unmapped" and (native.get("collection") != "single-step-pages"
                or any(raw.get(k) != fetch.get(k) for k in (
                    "address", "address_context", "cpu_mode", "code_bits", "project_segmented_address"))):
            raise ValueError("Protected trace projection differs from observed address context")
        if (raw.get("projection") != projection or raw.get("identity") != fetch["identity"]
                or raw.get("static_bytes_verified") is not fetch["static_bytes_verified"]
                or raw.get("project_address") != fetch["project_address"]
                or raw.get("execution_bytes") != fetch.get("execution_bytes")
                or raw.get("expected_runtime_bytes") != fetch.get("expected_runtime_bytes")
                or raw.get("observation") != fetch["observation"]
                or raw.get("branch") != fetch.get("branch")):
            raise ValueError("Rust-DOS trace projection differs from native or relocated image evidence")
        registers = {key: _native_hex(raw, key, 8) for key in (
            "eax", "ebx", "ecx", "edx", "esi", "edi", "ebp", "esp", "eip")}
        registers.update({key: _native_hex(raw, key, 4) for key in ("cs", "ds", "es", "ss", "fs", "gs")})
        address = dict(space="segmented", segment=registers["cs"], offset=registers["eip"])
        verified = projection == "verified"
        observation = dict(fetch["observation"], projection=projection, static_bytes_verified=verified)
        if "branch" in fetch:
            observation["branch"] = fetch["branch"]
        events.append(dict(sequence=raw.get("icount"), address=address, registers=registers,
                           cpu_mode=fetch.get("cpu_mode"), code_bits=fetch.get("code_bits"),
                           project_address=fetch["project_address"] if verified else None,
                           static_bytes_verified=verified, observation=observation,
                           address_context=fetch.get("address_context"), execution_bytes=fetch.get("execution_bytes")))
    return dict(version=document["version"], mapping=mapping, run=document["run"],
                observation_contract=document["observation_contract"], events=events,
                requested_count=document.get("requested_count"),
                complete=(document.get("complete") is True and native.get("truncated") is False
                          and native.get("dropped") == 0))
