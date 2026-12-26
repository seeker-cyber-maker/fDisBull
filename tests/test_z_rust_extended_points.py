"""Extended execution points must belong to one opted-in protected pause."""

from unittest.mock import Mock

import pytest

from fdisbull.rust_dos_ram import protected_execution_address
from test_z_rust_pause import guest as _guest

# Register the shared protected-mode snapshot as a local pytest fixture.
paused_guest = _guest


@pytest.fixture
def session(paused_guest):
    d = paused_guest
    d.native_extensions = True
    d.probe.native_instance = d.probe.status.return_value["instance"]
    d.version = {"id": 7}
    d._event = Mock()
    d.probe.registers.return_value["system"]["segments"]["cs"]["limit"] = "FFFFFFFF"
    d.probe.add_breakpoint.return_value = {"breakpoints": ["100000"]}
    return d


def point(at=0x100000):
    return {"space": "linear", "offset": at}


def refused(session, address, **params):
    original = session.probe
    with pytest.raises(ValueError):
        session.breakpoint(address, **params)
    original.add_breakpoint.assert_not_called()
    session.probe.add_breakpoint.assert_not_called()
    session._event.assert_not_called()
    assert not getattr(session, "_experiment_breakpoints", None)


@pytest.mark.parametrize("mb,at", [(8, 0x100000), (8, 0x7fffff), (32, 0xffffff)])
def test_ram_boundaries(session, mb, at):
    session.probe.status.return_value["memory"]["mb"] = mb
    assert protected_execution_address(session, at) == f"lin:0x{at:08X}"
    session.probe.add_breakpoint.assert_not_called()


@pytest.mark.parametrize("at", [True, 0xfffff, "100000", 0x800000, 0x1000000, 0x100000000])
def test_helper_requires_extended_installed_ram(session, at):
    if type(at) is int and at >= 0x1000000:
        session.probe.status.return_value["memory"]["mb"] = 32
    with pytest.raises(ValueError):
        protected_execution_address(session, at)


@pytest.mark.parametrize("offset", [0x100000, "0x100000"])
def test_extended_linear_dispatch_is_guarded(session, offset):
    session.probe.registers.return_value["system"]["segments"]["cs"]["limit"] = "00100000"
    reply = session.breakpoint(point(offset))
    session.probe.add_breakpoint.assert_called_once_with("lin:0x00100000", if_state_seq=34)
    assert reply["breakpoint_id"] == "100000"
    assert reply["project_address"] is None
    assert reply["static_bytes_verified"] is False and reply["bytes_verified"] is False
    assert session._experiment_breakpoints["100000"]["address"] == point(offset)


def test_conventional_dispatch_unchanged_without_extensions(session):
    session.native_extensions = False
    session.probe.add_breakpoint.return_value = {"breakpoints": ["90000"]}
    session.breakpoint(point(0x90000))
    session.probe.add_breakpoint.assert_called_once_with("lin:0x90000")
    session.probe.registers.assert_not_called()


@pytest.mark.parametrize("enabled", [False, None, 1])
def test_extended_requires_explicit_opt_in(session, enabled):
    session.native_extensions = enabled
    refused(session, point())


@pytest.mark.parametrize("address,params", [
    (dict(space="physical", offset=0x100000), {}),
    (dict(space="segmented", segment=0xb, offset=0x100000), {}),
    (dict(point(), segment=0xb), {}), ("lin:0x100000", {}), ("phys:0x100000", {}),
    (point(), {"cs": 11}), (point(), {"length": 2}), (point(True), {}),
    (point(0x800000), {}), (point(0x1000000), {}),
])
def test_no_implicit_or_out_of_domain_extended_point(session, address, params):
    refused(session, address, **params)


@pytest.mark.parametrize("path,value", [
    ("raw.cr0", "80000011"), ("raw.eflags", "00060202"), ("raw.cr0", "00000010"),
    ("cs.base", "00000010"), ("cs.limit", "000FFFFF"), ("cs.attr", "C07B"),
    ("cs.attr", "C0F3"), ("cs.selector", "0013"), ("raw.state_seq", 33),
    ("raw.stop_seq", 29), ("status.cs_ip", "000B:0000"), ("status.paused", False),
    ("status.program", ""), ("status.op", 41), ("status.instance", "cd" * 8),
    ("raw.instance", "cd" * 8),
])
def test_unqualified_cpu_never_installs(session, path, value):
    probe = session.probe
    raw = probe.registers.return_value
    sources = {"raw": raw, "status": probe.status.return_value, "cs": raw["system"]["segments"]["cs"]}
    source, field = path.split(".")
    sources[source][field] = value
    refused(session, point())


def test_consistent_16_bit_code_is_ineligible(session):
    raw = session.probe.registers.return_value
    raw.update(ip="1000", eip="00001000")
    session.probe.status.return_value["cs_ip"] = "000B:1000"
    raw["system"]["code32"] = False
    raw["system"]["segments"]["cs"]["attr"] = "80FB"
    refused(session, point())


@pytest.mark.parametrize("a20,stop_seq", [(False, 30), (True, 29)])
def test_disabled_or_stale_a20(session, a20, stop_seq):
    gate = session.probe._json_request
    gate.side_effect = None
    gate.return_value = dict(a20=a20, state_seq=34, stop_seq=stop_seq)
    refused(session, point())
    gate.assert_called_once_with("GET", "/api/xms", timeout=5, if_state_seq=34)


@pytest.mark.parametrize("changed", [
    dict(instance="cd" * 8), dict(state_seq=35), dict(stop_seq=31), dict(icount=11),
    dict(memory={"mb": 16}), dict(program="OTHER.COM"), dict(cs_ip="000B:00010001"),
    dict(cpu_mode="real"), dict(paused=False),
])
def test_transition_while_reading_gate_prevents_dispatch(session, changed):
    probe = session.probe
    original = probe._json_request.side_effect

    def change_status(*args, **kwargs):
        result = original(*args, **kwargs)
        probe.status.return_value = dict(probe.status.return_value, **changed)
        return result

    probe._json_request.side_effect = change_status
    refused(session, point())


@pytest.mark.parametrize("replacement", ["run", "probe"])
def test_replaced_owner_with_identical_counts_prevents_dispatch(session, replacement):
    probe = session.probe
    original = probe._json_request.side_effect

    def replace(*args, **kwargs):
        result = original(*args, **kwargs)
        if replacement == "run":
            session.run_id = "new"
        else:
            session.probe = Mock(native_instance=probe.native_instance)
            session.probe.status.return_value = probe.status.return_value
        return result

    probe._json_request.side_effect = replace
    refused(session, point())


def test_probe_passes_state_guard_to_transport(session):
    from fdisbull.rust_dos_probe import RustDOSProbe

    session.probe._json_request.side_effect = None
    RustDOSProbe.add_breakpoint(session.probe, "lin:0x00100000", if_state_seq=34)
    session.probe._json_request.assert_called_once_with(
        "POST", "/api/breakpoints", {"addr": "lin:0x00100000", "once": False},
        timeout=10.0, if_state_seq=34)


def test_batch_qualifies_all_high_points_before_first_dispatch(session):
    from fdisbull.z_rust_points import arm_points

    owned = []
    with pytest.raises(ValueError):
        arm_points(session, [0x90000, 0x100000, 0x800000], owned)
    assert owned == []
    session.probe.add_breakpoint.assert_not_called()


@pytest.mark.parametrize("at", [0x100000, 0x1000000 - 20])
def test_extended_callsite_request_preflight(at):
    from fdisbull.z_rust_requests import validate

    validate("capture-native-call", dict(name="demo", callsite=at, code_selector=11), None)
    validate("native-capture-watch", dict(name="demo", op="arm", callsites=[at], code_selector=11), None)
