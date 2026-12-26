"""Read-only CPU and RAM evidence for a flat protected-mode DOS program."""

from types import SimpleNamespace

from .rust_dos_boundary import _registers
from .rust_dos_deterministic import require_same_draw_stop
from .rust_dos_native_fetch import _same
from .rust_dos_probe import RustDOSProbeError, _valid_instance
from .rust_dos_ram import ram_stop, read_ram
from .rust_dos_trace import _native_hex
from .rust_dos_transfer import _cache, _u64


def _view(session, run, expected=None):
    """Pin the transport, including the status read inside ram_stop."""
    probe = session.probe

    def owner():
        if (session.closed or session.probe is not probe or type(run) is not str
                or not run.strip() or session.run_id != run):
            raise RustDOSProbeError("CPU context owner changed")

    def status():
        owner()
        current = probe.status()
        owner()
        if (not _valid_instance(current["instance"]) or current["quiescent"] is not True
                or current["op"] is not None or not _same(current["input_queue"], 0)
                or current["cpu_mode"] != "protected" or not _u64(current["icount"])
                or current["stop_seq"] > current["state_seq"]):
            raise RustDOSProbeError("Expected an idle protected CPU context")
        if expected is not None:
            require_same_draw_stop(expected, current, "CPU context observation")
            if not _same(expected["memory"], current["memory"]):
                raise RustDOSProbeError("CPU context RAM configuration changed")
        return current

    initial = status()
    expected = initial
    return SimpleNamespace(probe=probe, _raw_status=status, _check_program=session._check_program), initial


def _limits(system, regs):
    cpl = system["cpl"]
    if not _u64(cpl) or cpl > 3:
        raise RustDOSProbeError("Invalid CPU context privilege level")
    limits = {}
    for name in ("cs", "ss", "ds", "es"):
        cache = _cache(system["segments"][name])
        sel, attr = regs[name], cache["attr"]
        dpl = (attr >> 5) & 3
        # Present application segment, nonconforming code or writable
        # expand-up data. The accessed bit may vary.
        suitable = (attr & 0x9c == 0x98 if name == "cs" else attr & 0x9e == 0x92)
        privilege = (sel & 3 == cpl == dpl if name in ("cs", "ss") else max(cpl, sel & 3) <= dpl)
        if (sel < 4 or cache["selector"] != sel or cache["base"] or not suitable
                or not privilege or not attr & 0x4000 or attr & 0x2000):
            raise RustDOSProbeError(f"Unsuitable flat CPU context segment {name}")
        limits[name] = cache["limit"]
    if regs["eip"] > limits["cs"] or regs["esp"] > limits["ss"]:
        raise RustDOSProbeError("CPU context outside code or stack limit")
    return limits


def _capture(view, status, run, selector, expected_ip):
    raw = view.probe.registers()
    stop = ram_stop(view, status, raw)
    regs = _registers(raw)
    if (stop["address_context"]["paging_enabled"] or not _same(selector, regs["cs"])
            or (expected_ip is not None and not _same(expected_ip, regs["eip"]))):
        raise RustDOSProbeError("Unexpected CPU context paging or instruction address")
    for word in ("ax", "bx", "cx", "dx", "si", "di", "bp", "sp", "ip", "flags"):
        if _native_hex(raw, word, 4) != regs["e" + word] & 0xffff:
            raise RustDOSProbeError("Inconsistent CPU context register aliases")
    limits = _limits(raw["system"], regs)
    return dict(run=run, cpu_mode="protected", code_bits=32, flags=regs["eflags"],
                ip=regs["eip"], esp=regs["esp"], raw=raw, status=status, stop=stop,
                segments={k: regs[k] for k in ("cs", "ss", "ds", "es", "fs", "gs")},
                general={k: regs[k] for k in ("eax", "ebx", "ecx", "edx", "esi", "edi", "ebp", "esp")},
                icount=stop["icount"], state_seq=stop["state_seq"], stop_seq=stop["stop_seq"],
                cs_limit=limits["cs"], ss_limit=limits["ss"])


def observe(session, selector, *, expected_ip=None):
    """Qualify live registers. Journal registers can precede a paused edit."""
    try:
        run = session.run_id
        view, status = _view(session, run)
        return _capture(view, status, run, selector, expected_ip)
    except (KeyError, AttributeError, TypeError, ValueError) as exc:
        raise RustDOSProbeError("Invalid protected CPU context") from exc


def read_at(session, snapshot, address, length, *, space="data"):
    """Read one inclusive segment-bounded span at a still-current pause."""
    try:
        name = {"data": "ds", "code": "cs", "stack": "ss"}[space]
        if (type(address) is not int or address < 0 or type(length) is not int
                or not 1 <= length <= 65536):
            raise ValueError("Invalid RAM span")
        run = snapshot["run"]
        view, status = _view(session, run, snapshot["status"])
        current = _capture(view, status, run, snapshot["segments"]["cs"], snapshot["ip"])
        # Only request metadata may vary between register replies.
        if (any(not _same(value, snapshot[key]) for key, value in current.items()
                if key not in ("raw", "status"))
                or not _same(current["raw"]["system"], snapshot["raw"]["system"])):
            raise RustDOSProbeError("CPU context changed before RAM read")
        limit = _cache(current["raw"]["system"]["segments"][name])["limit"]
        if address + length - 1 > limit:
            raise ValueError("RAM span exceeds segment limit")
        data = read_ram(view, address, length, "linear", stop=current["stop"])
        view._raw_status()
        return data
    except (KeyError, AttributeError, TypeError, ValueError) as exc:
        raise RustDOSProbeError("Invalid CPU context or RAM span") from exc
