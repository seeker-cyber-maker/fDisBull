"""Logical write ranges built from stock Rust-DOS value-change watches.

The server checks physical values in order and returns at the first change.
When a store spans adjacent chunks, refresh only its changed siblings at
that same pause. Otherwise a second resume can stop again at the same PC.
"""

from .memory_search_runtime import _locked
from .rust_dos_probe import RustDOSProbeError


NATIVE_WIDTHS = (1, 2, 4)


def _parts(start, length):
    """An exact cover, including an unaligned start and a short tail."""
    while length:
        width = 4 if length >= 4 else 2 if length >= 2 else 1
        yield f"{start:05X}", width
        start += width
        length -= width


def _value(encoded, width):
    if (not isinstance(encoded, str) or len(encoded) != 2 * width
            or any(c not in "0123456789abcdefABCDEF" for c in encoded)):
        raise RustDOSProbeError("Incomplete native watchpoint value")
    return bytes.fromhex(encoded)[::-1]


def _confirmed(reply, expected, status):
    """Check identity and the exact physical controls after each mutation."""
    items = reply.get("watchpoints")
    if (not isinstance(items, list) or len(items) != len(expected)
            or any(reply.get(k) != status[k] for k in ("state_seq", "stop_seq"))
            or any(not isinstance(item, dict) or type(item.get("len")) is not int
                   or not isinstance(item.get("addr"), str) for item in items)
            or {item["addr"]: item["len"] for item in items} != expected):
        raise RustDOSProbeError("Range watchpoints or paused identity differ from the request")
    return {item["addr"]: _value(item.get("value"), item["len"]) for item in items}


class RustDOSRangeMixin:
    def _watch_inventory(self):
        """Expand owned logical definitions for comparison with the server."""
        result = {}
        for key, spec in getattr(self, "_experiment_breakpoints", {}).items():
            if not key.startswith("wp:"):
                continue
            if spec["length"] in NATIVE_WIDTHS:
                result[key[3:]] = spec["length"]
            else:
                result.update(_parts(int(key[3:], 16), spec["length"]))
        return result

    def _require_no_ranges(self):
        if getattr(self, "_watch_ranges", {}):
            raise ValueError("Wide watches require bounded run or step to coalesce native changes")

    def _range_overlap(self, start, size):
        for key, old in getattr(self, "_watch_ranges", {}).items():
            base = int(key[3:], 16)
            if start < base + len(old) and base < start + size:
                return key
        return None

    def _resample_wide_after_edit(self, edit):
        # A successful native debugger write resets *all* watch baselines.
        # A later guest stop must not include the diagnostic edit.
        status = self._raw_status()
        if (status.get("paused") is not True or type(edit.get("state_seq")) is not int
                or status["state_seq"] != edit["state_seq"] or status["stop_seq"] != edit.get("stop_seq")):
            raise RustDOSProbeError("Paused state changed while refreshing wide watches after edit")
        values = _confirmed(self.probe.watchpoints(), self._watch_inventory(), status)
        for key, previous in self._watch_ranges.items():
            parts = _parts(int(key[3:], 16), len(previous))
            self._watch_ranges[key] = b"".join(values[addr] for addr, _ in parts)

    def _range_items(self):
        items = []
        for key, before in self._watch_ranges.items():
            parts = _parts(int(key[3:], 16), len(before))
            items.append(dict(watchpoint_id=key, breakpoint_id=key, addr=key[3:], len=len(before),
                              native_parts=[dict(addr=a, len=n) for a, n in parts]))
        return items

    def _coincident_execution(self, paused, reason):
        """Stock checks watches before execution points and skips that PC on resume."""
        points = getattr(self, "_experiment_breakpoints", {})
        if paused.get("cpu_mode") not in ("real", "v86") or not paused.get("cs_ip"):
            return
        linear = self._runtime_linear(paused["cs_ip"])
        key = f"{linear:05X}"
        if key not in points or points[key]["access"] != "x":
            return
        raw = self.probe.registers()
        from .rust_dos_access import _segment
        from .rust_dos_trace import _native_hex
        cs = _native_hex(raw, "cs", 4)
        ip = _native_hex(raw, "eip", 8)
        _segment(raw, "cs", cs)
        if (_native_hex(raw, "cr0", 8) & 0x80000000 or ip > 0xffff or cs * 16 + ip != linear
                or any(raw.get(k) != paused[k] for k in ("stop_seq", "state_seq"))):
            raise RustDOSProbeError("Execution point at watch stop has no verified DOS address")
        reason["execution_breakpoint_ids"] = [key]
        reason["execution_observation"] = "paused PC at native value-change stop"
        reason.setdefault("breakpoint_ids", [reason["breakpoint_id"]]).append(key)

    def _range_mutation(self, status, expected, addr, size):
        if size is not None:
            expected[addr] = size
            reply = self.probe._json_request("POST", "/api/watchpoints",
                                             {"addr": "phys:0x" + addr, "len": size},
                                             timeout=5, if_state_seq=status["state_seq"])
        else:
            del expected[addr]
            reply = self.probe._json_request("DELETE", "/api/watchpoints?addr=" + addr, {},
                                             timeout=5, if_state_seq=status["state_seq"])
        return _confirmed(reply, expected, status)

    @_locked
    def _watch_range(self, address, cs, length, runtime, project):
        status = self._search_paused()
        self._native_control_ids()
        start = self._runtime_linear(runtime)
        if start < 0x500 or start + length > 0xa0000:
            raise ValueError("Wide watches require conventional DOS RAM above the BIOS data area")
        expected = self._watch_inventory()
        if any(start < self._runtime_linear(k) + n and self._runtime_linear(k) < start + length
               for k, n in expected.items()):
            raise ValueError("Wide watch overlaps an existing watchpoint")
        if any(len(a) != 5 or any(c not in "0123456789ABCDEF" for c in a) for a in expected):
            raise ValueError("Wide watches can only share physical DOS watches")
        parts = list(_parts(start, length))
        key = "wp:" + parts[0][0]
        try:
            for addr, size in parts:
                values = self._range_mutation(status, expected, addr, size)
            data = b"".join(values[addr] for addr, _ in parts)
            if self._search_paused() != status:
                raise RustDOSProbeError("Guest changed during wide watch registration")
            if not self._watch_ranges:
                # Include existing single-width points in the same pause.
                # A single store may also reach an adjacent operator point.
                for item in getattr(self, "_experiment_breakpoints", {}):
                    if item.startswith("wp:"):
                        self._watch_ranges[item] = values[item[3:]]
            self._watch_ranges[key] = data
            self._remember_rust_control(key, dict(address=address, cs=cs, access="w", length=length, view="static"))
            result = dict(run=self.run_id, backend=self.backend_name, address=runtime,
                          project_address=hex(project) if project is not None else None,
                          access="w", length=length, watchpoint_id=key, watchpoints=self._range_items(),
                          observation="value_change", hardware_bus_observed=False)
            self._event("data-breakpoint", result)
            return result
        except BaseException as error:
            self._close_after_error(error)
            raise

    @_locked
    def _delete_range(self, key):
        self._native_control_ids()
        status = self._raw_status()
        parts = list(_parts(int(key[3:], 16), len(self._watch_ranges[key])))
        expected = self._watch_inventory()
        try:
            for addr, _ in parts:
                self._range_mutation(status, expected, addr, None)
            del self._watch_ranges[key]
            if all(len(data) in NATIVE_WIDTHS for data in self._watch_ranges.values()):
                self._watch_ranges.clear()
            self._forget_rust_control(key)
            self._data_breakpoints.discard(key)
            getattr(self, "_hooks", {}).pop(key, None)
            result = dict(run=self.run_id, backend=self.backend_name, deleted=key, native_count=len(parts))
            self._event("delete-watchpoint", result)
            return result
        except BaseException as error:
            self._close_after_error(error)
            raise

    @_locked
    def _range_changes(self, key, status, watch):
        """Check the native trigger, then coalesce changes in registration order."""
        expected = self._watch_inventory()
        try:
            values = _confirmed(self.probe.watchpoints(), expected, status)
            trigger = watch["addr"]
            size = expected.get(trigger)
            offset = int(trigger, 16) - int(key[3:], 16)
            before = self._watch_ranges[key]
            if (size is None or watch.get("len") != size
                    or _value(watch.get("old"), size) != before[offset:offset + size]
                    or _value(watch.get("new"), size) != values[trigger]
                    or values[trigger] == before[offset:offset + size]):
                raise RustDOSProbeError("Native change does not match the wide watch baseline")
            changes = {}
            for identifier, before in self._watch_ranges.items():
                start = int(identifier[3:], 16)
                parts = list(_parts(start, len(before)))
                after = b"".join(values[addr] for addr, _ in parts)
                if before == after:
                    continue
                rearmed = []
                for part, width in parts:
                    index = int(part, 16) - start
                    if part != trigger and values[part] != before[index:index + width]:
                        observed = self._range_mutation(status, expected, part, width)
                        if observed != values:
                            raise RustDOSProbeError("Values changed while refreshing native controls")
                        rearmed.append(part)
                changes[identifier] = dict(
                    address=identifier[3:], length=len(before), before_hex=before.hex(), after_hex=after.hex(),
                    changed_offsets=[i for i, (x, y) in enumerate(zip(before, after, strict=True)) if x != y],
                    rearmed=rearmed, hardware_bus_observed=False)
                self._watch_ranges[identifier] = after
            live = self._raw_status()
            if live.get("paused") is not True or any(
                    live.get(k) != status[k] for k in ("state_seq", "stop_seq", "icount", "cs_ip")):
                raise RustDOSProbeError("Guest changed during wide watch readback")
            return changes
        except BaseException as error:
            self._close_after_error(error)
            raise
