"""Temporary execution points for one controller-owned, paused Rust-DOS guest.

Keep the original owned list private until cleanup. The server has address
IDs, not generation IDs. As with native experiments this requires exclusive
control of the guest. Session-local references detect adapter ID reuse.
"""

from .memory_search_runtime import _locked


def _inventory(session):
    run, probe = session.run_id, session.probe
    if (session.backend_name != "rust-dos" or session.closed
            or session.metadata["capabilities"].get("breakpoints") is not True
            or getattr(session, "_arming_hook", False)):
        raise ValueError("Rust-DOS execution breakpoints unavailable")
    session._require_native_execution()
    ids = session._native_control_ids()
    if session.run_id != run or session.probe is not probe or session.closed:
        raise ValueError("Rust-DOS point owner changed during inventory")
    registry = dict(getattr(session, "_experiment_breakpoints", {}))
    if ids != set(registry) or not set(getattr(session, "_hooks", {})) <= ids:
        raise ValueError("Unknown Rust-DOS debugger controls")
    return registry


def _verify(session, expected):
    current = _inventory(session)
    if current.keys() != expected.keys() or any(current[k] is not v for k, v in expected.items()):
        raise ValueError("Rust-DOS control ownership changed")


def _check_overlap(session, registry, addresses):
    for key, spec in registry.items():
        start = session._runtime_linear(key.removeprefix("wp:"))
        length = spec["length"]
        if type(length) is not int or length <= 0 or spec["access"] != ("w" if key.startswith("wp:") else "x"):
            raise ValueError("Unknown Rust-DOS control definition")
        if any(start <= addr < start + length for addr in addresses):
            raise ValueError(f"Execution point overlaps existing debugger control {key}")


def _matches(spec, addr):
    return (type(spec) is dict and spec.get("access") == "x" and spec.get("length") == 1
            and spec.get("address") == dict(space="linear", offset=addr))


@_locked
def arm_points(session, addresses, owned):
    """Install a validated batch or roll back only acknowledged insertions."""
    if type(owned) is not list or owned:
        raise ValueError("Expected an empty owned list")
    limit = 0x1000000 if getattr(session, "native_extensions", False) is True else 0x100000
    if (type(addresses) not in (list, tuple) or not 1 <= len(addresses) <= 16
            or any(type(addr) is not int or not 0 <= addr < limit for addr in addresses)
            or len(set(addresses)) != len(addresses)):
        raise ValueError("Expected 1..16 distinct linear execution addresses in guest RAM")
    if any(addr >= 0x100000 for addr in addresses):
        from .rust_dos_ram import protected_execution_address
        for addr in addresses:
            if addr >= 0x100000:
                protected_execution_address(session, addr)
    expected = _inventory(session)
    _check_overlap(session, expected, addresses)
    run, probe = session.run_id, session.probe
    if not hasattr(session, "_z_point_owners"):
        session._z_point_owners = {}
    try:
        for addr in addresses:
            if session.run_id != run or session.probe is not probe:
                raise ValueError("Rust-DOS point owner changed")
            reply = session.breakpoint(dict(space="linear", offset=addr))
            key = reply.get("breakpoint_id")
            spec = session._experiment_breakpoints.get(key)
            if (session.run_id != run or session.probe is not probe
                    or reply.get("run") != run or reply.get("backend") != "rust-dos"
                    or type(key) is not str or key in expected or key.startswith("wp:")
                    or session._runtime_linear(key) != addr or not _matches(spec, addr)
                    or key in getattr(session, "_hooks", {})):
                raise ValueError("Unconfirmed Rust-DOS insertion, inspect paused controls")
            record = dict(callsite=addr, breakpoint_id=key)
            session._z_point_owners[id(record)] = (record, owned, run, probe, spec, addr, key)
            owned.append(record)
            expected[key] = spec
            _verify(session, expected)
    except Exception as error:
        try:
            cleanup_points(session, owned)
        except Exception as cleanup:
            raise RuntimeError(f"Arming failed and cleanup is incomplete. {cleanup}") from error
        raise


def _remove(session, owned, record):
    owners = getattr(session, "_z_point_owners", {})
    token = owners.get(id(record))
    if not token:
        raise ValueError("No ownership proof or prior deletion uncertain")
    original, batch, run, probe, spec, addr, key = token
    expected = _inventory(session)
    if (record is not original or owned is not batch or session.run_id != run or session.probe is not probe
            or record != dict(callsite=addr, breakpoint_id=key) or expected.get(key) is not spec
            or not _matches(spec, addr) or key in getattr(session, "_hooks", {})):
        raise ValueError("Breakpoint ownership changed")
    del expected[key]
    # Consume authority before dispatch. A lost acknowledgement must never
    # trigger a second deletion of a potentially recycled address.
    del owners[id(record)]
    reply = session.delete_breakpoint(key)
    if (session.run_id != run or session.probe is not probe or reply.get("deleted") != key
            or reply.get("run") != run or reply.get("backend") != "rust-dos"):
        raise ValueError("Unconfirmed breakpoint deletion")
    _verify(session, expected)


@_locked
def cleanup_points(session, owned):
    """Remove confirmed points in reverse order, retaining unresolved records."""
    if type(owned) is not list:
        raise ValueError("Expected the original owned list")
    failures = []
    for index in reversed(range(len(owned))):
        record = owned[index]
        try:
            _remove(session, owned, record)
        except Exception as error:
            key = record.get("breakpoint_id") if isinstance(record, dict) else None
            failures.append(f"{key}: {error}")
        else:
            del owned[index]
    if failures:
        raise RuntimeError("Inspect paused Rust-DOS controls before continuing. " + ", ".join(failures))
