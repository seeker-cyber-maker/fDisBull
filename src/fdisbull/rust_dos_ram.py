"""Explicit guest RAM domains for witnessed memory and scalar snapshots.

Physical addresses do not follow the current page tables. Linear bindings
require paging off. A snapshot can additionally verify 386 translations.
None of these addresses is a DOS code address.
"""

import base64
from collections import Counter
from contextlib import contextmanager
import time
from types import SimpleNamespace

from .rust_dos_boundary import _registers
from .rust_dos_probe import RustDOSProbeError
from .rust_dos_trace import _native_hex
from .rust_dos_transfer import _cache, _identity


def ram_stop(session, status, raw=None):
    """Bind the CPU, installed RAM and A20 gate to one observed pause."""
    session._check_program(status)
    try:
        seq, stopped = _identity(status)
        mode = status["cpu_mode"]
        mb = status["memory"]["mb"]
        if (status["paused"] is not True or mode not in ("real", "v86", "protected")
                or type(mb) is not int or not 1 <= mb <= 4096
                or not isinstance(status["program"], str) or not status["program"].strip()):
            raise RustDOSProbeError("Expected an owned paused program and known guest RAM")
        if raw is None:
            raw = session.probe.registers()
        registers = _registers(raw)
        system = raw["system"]
        cr0 = _native_hex(raw, "cr0", 8)
        eip = registers["eip"]
        cs = _cache(system["segments"]["cs"])
        ss = _cache(system["segments"]["ss"])
        pc = f'{registers["cs"]:04X}:{eip:0{8 if eip > 0xffff else 4}X}'
        if (_identity(raw) != (seq, stopped) or system["mode"] != mode
                or type(status["icount"]) is not int or status["icount"] < 0
                or bool(cr0 & 1) != (mode != "real")
                or bool(registers["eflags"] & 0x20000) != (mode == "v86")
                or (mode == "real" and cr0 & 0x80000000)
                or (mode != "protected" and (system["code32"] is not False or eip > 0xffff))
                or system["code32"] is not bool(cs["attr"] & 0x4000)
                or cs["selector"] != registers["cs"] or ss["selector"] != registers["ss"]
                or _native_hex(raw, "ip", 4) != eip & 0xffff or status["cs_ip"] != pc):
            raise RustDOSProbeError("Inconsistent RAM observation mode, PC or stop")
        gate = session.probe._json_request("GET", "/api/xms", timeout=5, if_state_seq=seq)
        final = session._raw_status()
        if (_identity(gate) != (seq, stopped) or type(gate["a20"]) is not bool
                or _identity(final) != (seq, stopped)
                or final["paused"] is not True or type(final["icount"]) is not int
                or type(final["memory"]["mb"]) is not int or any(status[k] != final[k] for k in
                       ("paused", "cpu_mode", "cs_ip", "program", "memory", "icount"))):
            raise RustDOSProbeError("Guest RAM or A20 observation changed during capture")
        context = dict(cpu_mode=mode, paging_enabled=bool(cr0 & 0x80000000),
                       a20_enabled=gate["a20"], ram_bytes=mb << 20,
                       code_bits=32 if system["code32"] else 16,
                       stack_bits=32 if ss["attr"] & 0x4000 else 16,
                       cr0=f"0x{cr0:08X}", cr3="0x%08X" % _native_hex(system, "cr3", 8),
                       cr4="0x%08X" % _native_hex(system, "cr4", 8))
        return dict(state_seq=seq, stop_seq=stopped, icount=status["icount"], program=status["program"], cs=raw["cs"],
                    eip=raw["eip"], cpu_mode=mode, cr0=raw["cr0"], address_context=context)
    except RustDOSProbeError:
        raise
    except (KeyError, TypeError, AttributeError, ValueError) as error:
        raise RustDOSProbeError("Invalid stopped guest RAM observation") from error


def ram_domain(context, space):
    if space == "physical":
        # The same physical bytes can remain visible after a mode change.
        return dict(space=space, ram_bytes=context["ram_bytes"], program=context["program"],
                    a20_enabled=context["a20_enabled"])
    if space != "linear":
        raise ValueError("Expected a physical or linear guest RAM address")
    if context["paging_enabled"]:
        raise ValueError("Paged linear bindings require qualified page mappings. Use explicit physical RAM")
    return dict(space=space, **context)


def qualify(context, space, address, length):
    domain = ram_domain(context, space)
    if type(address) is not int or type(length) is not int or length < 1:
        raise ValueError("Invalid guest RAM span")
    end = address + length
    conventional = 0x500 <= address and end <= 0xA0000
    extended = (0x100000 <= address and end <= min(context["ram_bytes"], 0x1000000)
                and context["a20_enabled"] is True
                and (space == "physical" or context["cpu_mode"] == "protected"))
    if not (conventional or extended):
        raise ValueError("Expected conventional RAM at 0x500..0x9ffff or A20-enabled guest RAM below 16 MiB")
    return domain


def protected_execution_address(session, address, *, expected=None):
    """One explicit byte of flat, unpaged executable guest RAM above 1 MiB."""
    from .rust_dos_probe import _valid_instance

    if expected is None:
        expected = session.run_id, session.probe, session._raw_status()
    run, probe, status = expected
    instance = getattr(probe, "native_instance", None)

    def pinner():
        return (not session.closed and type(run) is str and bool(run) and session.run_id == run
                and session.probe is probe and _valid_instance(instance)
                and probe.native_instance == instance)

    if not pinner() or status.get("instance") != instance or status.get("op") is not None:
        raise RustDOSProbeError("Different extended execution owner or pending operation")
    raw = probe.registers()
    stop = ram_stop(session, status, raw)
    current = session._raw_status()
    if (not pinner() or current.get("instance") != instance or raw.get("instance", instance) != instance
            or _identity(current) != _identity(status) or current.get("paused") is not True
            or current.get("op") is not None or current.get("program") != stop["program"]
            or current.get("icount") != stop["icount"] or current.get("cs_ip") != status["cs_ip"]):
        raise RustDOSProbeError("Extended execution owner or pause changed")
    context = stop["address_context"]
    cs = _cache(raw["system"]["segments"]["cs"])
    if (context["cpu_mode"] != "protected" or context["code_bits"] != 32
            or cs["base"] != 0 or cs["attr"] & 0x9c != 0x98
            or type(address) is not int or not 0x100000 <= address <= cs["limit"]):
        raise ValueError("Extended execution point needs a flat 32-bit CS within its limit")
    qualify(context, "linear", address, 1)
    return _query("linear", address)


def _query(space, address):
    prefix = "phys" if space == "physical" else "lin"
    return f"{prefix}:0x{address:08X}"


def _spans(pages, address, length):
    """Yield only the requested part of each physical frame, in linear order."""
    for page in pages:
        linear = int(page["linear"], 16)
        start = max(linear, address)
        end = min(linear + 4096, address + length)
        yield int(page["physical"], 16) + start - linear, end - start


def page_mapping(session, stop, address, length):
    """Walk a paused guest's non-PAE tables without assuming a task identity."""
    from .memory_search_runtime import _mapped_pages

    context = dict(stop["address_context"], program=stop["program"])
    if (context["cpu_mode"] != "protected" or not context["paging_enabled"]
            or not 0 <= address < address + length <= 1 << 32):
        raise ValueError("Expected a paged protected guest and a bounded linear range")
    state = dict(cpu_mode="protected", a20=context["a20_enabled"], machine_vcpus=1,
                 register_context_match=True, control={key.upper(): context[key] for key in ("cr0", "cr3", "cr4")})
    identity, pages = _mapped_pages(address, length, state, lambda base, size:
                                     read_ram(session, base, size, "physical", stop=stop))
    for physical, size in _spans(pages, address, length):
        qualify(context, "physical", physical, size)
    identity.update(rust_dos_program=stop["program"], ram_bytes=context["ram_bytes"])
    return identity, pages


def selected_pages(captured, address, length):
    """Reject writes to aliased data or observed page tables before journaling."""
    if not captured:
        raise ValueError("Paged linear edits require a captured memory search mapping")
    start = address & ~4095
    subset = [p for p in captured if start <= int(p["linear"], 16) < address + length]
    if [int(p["linear"], 16) for p in subset] != list(range(start, address + length, 4096)):
        raise ValueError("Linear RAM edit lacks a complete page observation")
    tables = {int(e["address"], 16) & ~4095 for p in captured for e in p["entries"]}
    frames = Counter(int(p["physical"], 16) for p in captured)
    for page in subset:
        frame = int(page["physical"], 16)
        if (frame in tables or frames[frame] != 1 or len(page["entries"]) != 2
                or any(not int(e["value"], 16) & 2 for e in page["entries"])):
            raise ValueError("Paged edits require distinct writable RAM outside the observed page tables")
    return subset


def read_ram(session, address, length, space, *, stop=None, limit=65536):
    if stop is None:
        stop = ram_stop(session, session._raw_status())
    context = dict(stop["address_context"], program=stop["program"])
    if type(length) is not int or not 1 <= length <= limit:
        raise ValueError(f"RAM read length must be between 1 and {limit} bytes")
    if space == "linear" and context["paging_enabled"]:
        _, pages = page_mapping(session, stop, address, length)
        physical = b"".join(read_ram(session, at, size, "physical", stop=stop)
                            for at, size in _spans(pages, address, length))
    else:
        qualify(context, space, address, length)
        physical = None
    try:
        raw = session.probe._json_request(
            "GET", f"/api/memory?addr={_query(space, address)}&len={length}&format=base64",
            timeout=10, if_state_seq=stop["state_seq"])
    except RustDOSProbeError:
        raise
    except ValueError as error:
        raise RustDOSProbeError("Invalid guest RAM transport reply") from error
    try:
        data = base64.b64decode(raw["base64"], validate=True)
        # GET echoes the address in the requested space. A successful PUT
        # reports the first physical location and the optional linear one.
        if (_identity(raw) != _identity(stop) or raw["addr"] != f"{address:05X}"
                or type(raw["len"]) is not int or raw["len"] != length or len(data) != length):
            raise RustDOSProbeError("RAM reply has the wrong address, length or stop")
    except (KeyError, TypeError, ValueError) as error:
        raise RustDOSProbeError("Invalid guest RAM readback") from error
    if physical is not None and data != physical:
        raise RustDOSProbeError("Linear bytes differ from the observed physical page contents")
    return data


@contextmanager
def paused_linear_reader(session, *, expected=None):
    """Supply one bounded, read-only view, even across analyzer callbacks."""
    from .operation_budget import request_deadline
    from .rust_dos_deterministic import require_same_draw_stop
    from .rust_dos_native_fetch import _same
    from .rust_dos_probe import _valid_instance

    operation = 'save inspection' if expected is None else 'context sampling'
    probe, run = session.probe, session.run_id
    deadline = request_deadline(session, 60000)
    outer = getattr(probe, "_request_deadline", None)
    if outer is not None:
        deadline = min(deadline, outer)

    def check_owner():
        if session.probe is not probe or not run or session.run_id != run or session.closed:
            raise RustDOSProbeError(f"Rust-DOS session changed during {operation}")
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Read deadline exceeded during {operation}")

    def check(current):
        check_owner()
        if (not _valid_instance(current.get("instance"))
                or current.get("quiescent") is not True or "op" not in current or current["op"] is not None
                or current.get("input_queue") != 0):
            raise RustDOSProbeError(f"Expected one idle, paused Rust-DOS session during {operation}")
        require_same_draw_stop(initial, current, operation)

    def status():
        check_owner()
        current = probe.status()
        check(current)
        return current

    # Pin the transport even for nested page-table reads. Never follow a
    # replacement probe with an earlier process's sequence numbers.
    view = SimpleNamespace(probe=probe, _raw_status=status, _check_program=session._check_program)

    # Both analyzers tolerate absent literals or unmapped spans. They also
    # catch transport exceptions. Remember any failed observation outside
    # the callback so it cannot be committed as a partial result.
    failure = None

    def read(address, size):
        nonlocal failure
        if not active or failure is not None:
            raise RustDOSProbeError("Paused RAM reader is no longer active")
        try:
            check_owner()
            return read_ram(view, address, size, "linear", stop=stop)
        except Exception as error:
            # Only plain ValueError denotes an unqualified local RAM span.
            # RustDOSProbeError and conflicts are ValueError subclasses.
            if type(error) is not ValueError:
                failure = error
            raise

    with probe.request_budget(deadline):
        check_owner()
        initial = probe.status()
        check(initial)
        if expected is not None:
            require_same_draw_stop(expected, initial, operation)
            if not _same(expected.get("memory"), initial.get("memory")):
                raise RustDOSProbeError("RAM configuration changed since the sample")
        stop = ram_stop(view, initial)
        if expected is not None:
            # Protected EIP may have significant bits above the IP alias.
            regs = expected["stop"]["registers"]
            ip = regs["eip" if stop["cpu_mode"] == "protected" else "ip"]
            if int(stop["cs"], 16) != int(regs["cs"], 16) or int(stop["eip"], 16) != int(ip, 16):
                raise RustDOSProbeError("Journal position differs from the paused RAM context")
        active = True
        try:
            yield read
        finally:
            active = False
        if failure is not None:
            raise failure
        if not _same(stop, ram_stop(view, status())):
            raise RustDOSProbeError(f"Guest RAM context changed during {operation}")


def write_ram(session, address, replacement, expected, space, capture_seq, *, pages=()):
    """A witness or captured search plan must precede this guarded write."""
    before = ram_stop(session, session._raw_status())
    context = dict(before["address_context"], program=before["program"])
    if type(capture_seq) is not int or before["state_seq"] != capture_seq:
        raise ValueError("Paused state changed since memory capture, edit refused")
    if not 1 <= len(expected) == len(replacement) <= 65536:
        raise ValueError("Invalid guest RAM replacement extent")
    if space == "linear" and context["paging_enabled"]:
        subset = selected_pages(pages, address, len(expected))
        _, current = page_mapping(session, before, address, len(expected))
        if subset != current:
            raise ValueError("Linear RAM edit mapping changed after capture")
        physical = int(current[0]["physical"], 16) + (address & 4095)
    else:
        qualify(context, space, address, len(expected))
        physical = address
    reply = session.probe.write_memory(_query(space, address), replacement.hex(),
                                       expected_hex=expected.hex(), state_seq=capture_seq)
    # The caller owns teardown after an uncertain dispatch. Never replay it.
    seq, stopped = _identity(reply)
    after = ram_stop(session, session._raw_status())
    if (reply.get("ok") is not True or reply.get("addr") != f"{physical:05X}"
            or "linear" not in reply or reply["linear"] != (None if space == "physical" else f"{address:08X}")
            or reply.get("page_file") is not False or type(reply.get("written")) is not int
            or reply["written"] != len(replacement) or bytes.fromhex(reply["old"]) != expected
            or bytes.fromhex(reply["new"]) != replacement or seq <= capture_seq
            or stopped != before["stop_seq"] or after != dict(before, state_seq=seq)
            or read_ram(session, address, len(expected), space, stop=after) != replacement):
        raise RustDOSProbeError("Explicit guest RAM write failed verification")
    if getattr(session, "_watch_ranges", None):
        session._resample_wide_after_edit(reply)
    return after
