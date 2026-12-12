"""Comparable stopped DOS state and guest-only frame history evidence."""

import base64
import hashlib

from .rust_dos_boundary import _registers
from .rust_dos_probe import RustDOSProbeError
from .rust_dos_trace import _native_hex


_RAM_SIZE = 640 * 1024
_RAM_QUERY = f"/api/memory?addr={{prefix}}0x00000&len={_RAM_SIZE}&format=base64"


def _u64(value):
    return type(value) is int and 0 <= value < 2**64


def _identity(reply):
    pair = reply["state_seq"], reply["stop_seq"]
    if not all(_u64(n) and n > 0 for n in pair):
        raise RustDOSProbeError("Missing stopped transfer identity")
    return pair


def _status(status, allow_ended, allow_mode_change):
    ns = status["activity"]["emulated_ns"]
    ms = status["deterministic"]["emulated_ms"]
    program = status["program"]
    cycles = status["cycles_per_ms"]
    ended = allow_ended is True and program == ""
    modes = ("real", "v86", "protected") if allow_mode_change is True else ("real", "v86")
    if (status["paused"] is not True or not isinstance(program, str)
            or (not ended and not program.strip())
            or status["cpu_mode"] not in modes
            or not _u64(status["icount"]) or not _u64(cycles) or not cycles
            or not _u64(ns) or not _u64(ms) or ms != ns // 1_000_000):
        raise RustDOSProbeError("Expected a paused deterministic DOS program for transfer")
    return dict(program=program, cpu_mode=status["cpu_mode"], cs_ip=status["cs_ip"],
                cycles_per_ms=cycles, icount=status["icount"], guest_ns=ns)


def _cache(cache):
    return {key: _native_hex(cache, key, digits) for key, digits in
            (("selector", 4), ("attr", 4), ("base", 8), ("limit", 8))}


def _extended_system(system):
    """Compare native descriptor and paging state without mapping a selector to DOS."""
    cpl = system["cpl"]
    if not _u64(cpl) or cpl > 3 or (system["mode"] == "v86" and cpl != 3):
        raise RustDOSProbeError("Invalid transfer privilege level")
    result = dict(cpl=cpl, code32=system["code32"])
    for key in ("cr2", "cr3", "cr4"):
        result[key] = _native_hex(system, key, 8)
    for key in ("gdtr", "idtr"):
        table = system[key]
        result[key] = dict(base=_native_hex(table, "base", 8), limit=_native_hex(table, "limit", 4))
    for key in ("ldtr", "tr"):
        result[key] = _cache(system[key])
    return result


def snapshot(probe, *, allow_ended=False, expected_stop=None, allow_mode_change=False):
    """Compare portable fields only. Stop sequences are local to each process.

    The caller must independently confirm an exit before accepting an empty
    program name, including on a subsequent load of the same stopped state.
    Mode changes are opt-in only for comparing an endpoint and its restore.
    Protected CS:EIP values describe the CPU, without a DOS source address.
    """
    try:
        initial = probe.status()
        identity = _identity(initial)
        if expected_stop is not None and _identity(expected_stop) != identity:
            raise RustDOSProbeError("Transfer snapshot belongs to another expected stop")
        state = _status(initial, allow_ended, allow_mode_change)
        raw = probe.registers()
        if _identity(raw) != identity:
            raise RustDOSProbeError("Transfer registers belong to another stop")
        regs = _registers(raw)
        system = raw["system"]
        cr0 = _native_hex(raw, "cr0", 8)
        mode = state["cpu_mode"]
        paged = bool(cr0 & 0x80000000)
        physical = mode == "protected" or paged
        ip = regs["eip"]
        width = 8 if ip > 0xffff else 4
        if (system["mode"] != mode or bool(cr0 & 1) != (mode != "real")
                or bool(regs["eflags"] & 0x20000) != (mode == "v86")
                or (paged and (allow_mode_change is not True or mode == "real"))
                or (mode != "protected" and (system["code32"] is not False or ip > 0xffff))
                or (ip & 0xffff) != _native_hex(raw, "ip", 4)
                or state["cs_ip"] != f'{regs["cs"]:04X}:{ip:0{width}X}'):
            raise RustDOSProbeError("Inconsistent transfer mode or instruction pointer")
        segments = {}
        for name in ("cs", "ds", "es", "ss", "fs", "gs"):
            segments[name] = _cache(system["segments"][name])
            if segments[name]["selector"] != regs[name]:
                raise RustDOSProbeError("Transfer segment selector mismatch")
        if system["code32"] is not bool(segments["cs"]["attr"] & 0x4000):
            raise RustDOSProbeError("Transfer code width disagrees with CS attributes")
        state_system = _extended_system(system) if physical else None

        # Stock /api/memory allows a single read up to 1 MiB. This private
        # request keeps the general-purpose probe.memory() limit unchanged.
        query = _RAM_QUERY.format(prefix="" if physical else "lin:")
        page = probe._json_request("GET", query, timeout=10.0, if_state_seq=identity[0])
        if (_identity(page) != identity or page["addr"] != "00000"
                or not _u64(page["len"]) or page["len"] != _RAM_SIZE
                or not isinstance(page["base64"], str)):
            raise RustDOSProbeError("Inconsistent transfer RAM response")
        ram = base64.b64decode(page["base64"], validate=True)
        if len(ram) != _RAM_SIZE:
            raise RustDOSProbeError("Incomplete transfer RAM")
        final = probe.status()
        if _identity(final) != identity or _status(final, allow_ended, allow_mode_change) != state:
            raise RustDOSProbeError("Transfer endpoint changed during snapshot")
        if physical:
            state["system"] = state_system
        return dict(state, registers=regs, segments=segments, cr0=cr0,
                    ram_sha256=hashlib.sha256(ram).hexdigest())
    except RustDOSProbeError:
        raise
    except (KeyError, AttributeError, TypeError, ValueError) as exc:
        raise RustDOSProbeError("Invalid transfer snapshot response") from exc


class FrameHistory:
    """Summarize contiguous frame pages using only the previous guest time.

    The host keeps a rolling history of 1,024 frames. Sample it while a
    long operation runs and never infer what happened across a lost page.
    The first frame must fit, but only adjacent frame pairs count as evidence.
    """

    def __init__(self, after, start_ns):
        self.cursor = after
        self.start_ns = start_ns
        self.valid = _u64(after) and _u64(start_ns)
        self.previous = None
        self.records = self.streak = self.longest = self.pages = 0

    def collect(self, probe, timeout):
        if not self.valid:
            return
        try:
            self.append(probe.frames(after=self.cursor, timeout=timeout))
        except RustDOSProbeError:
            # An optional observation can lose evidence without losing the
            # machine. Keep waiting for the original operation and verify it.
            self.valid = False

    def append(self, page):
        if not self.valid or not isinstance(page, dict):
            self.valid = False
            return
        first, count, ends = page.get("first"), page.get("count"), page.get("end_ms")
        if (not _u64(first) or not _u64(count) or first != self.cursor
                or not isinstance(ends, list) or len(ends) > 1024 or count - first != len(ends)):
            self.valid = False
            return
        # /api/frames rounds guest end_ms to hundredths. Use those units
        # so a final sub-instruction overrun does not look like a gap.
        lower = (self.start_ns + 5000) // 10000
        for ms in ends:
            if type(ms) not in (int, float) or not 0 <= ms < 2**64 / 1_000_000:
                self.valid = False
                return
            point = round(ms * 100)
            delta = point - (lower if self.previous is None else self.previous)
            if ms != point / 100 or not 0 < delta <= 14000:
                self.valid = False
                return
            if self.previous is not None:
                # Eight 16.667 ms frames rounded down to the 10 ms input tick.
                self.streak = self.streak + 1 if 12900 <= delta <= 13100 else 0
                self.longest = max(self.longest, self.streak)
            self.previous = point
        self.cursor = count
        self.records += len(ends)
        self.pages += bool(ends)

    def finish(self, end_ns):
        if (not self.valid or not _u64(end_ns) or self.start_ns >= end_ns or not self.records
                or self.previous != (end_ns + 5000) // 10000):
            return dict(observed=False, complete=False, records=0, consecutive=0)
        return dict(observed=self.longest >= 2, complete=True, records=self.records, consecutive=self.longest)


def batching(page, after, start_ns, end_ns):
    """Check a single frame page using the same rules as a running worker."""
    history = FrameHistory(after, start_ns)
    history.append(page)
    return history.finish(end_ns)
