"""Paused session control ownership, without a guest."""

from copy import deepcopy

import pytest

from fdisbull.rust_dos_backend import RustDOSSession
from fdisbull.z_rust_points import arm_points, cleanup_points


class Session:
    backend_name = "rust-dos"
    closed = False
    run_id = "test"
    _runtime_linear = staticmethod(RustDOSSession._runtime_linear)
    _require_native_execution = RustDOSSession._require_native_execution
    fail_add = fail_delete = None

    def __init__(self):
        self.probe = object()
        self.metadata = dict(capabilities=dict(breakpoints=True))
        self._experiment_breakpoints = {"000AA": dict(access="x", length=1),
                                       "wp:000C0": dict(access="w", length=4)}
        self._hooks = {"000AA": {}}
        self.native = set(self._experiment_breakpoints)
        self.adds = []
        self.deletes = []

    def _native_control_ids(self):
        if self.native != set(self._experiment_breakpoints):
            raise ValueError("Untracked point")
        return set(self.native)

    def breakpoint(self, address):
        addr = address["offset"]
        self.adds.append(addr)
        if addr == self.fail_add:
            raise TimeoutError("insertion")
        key = f"{addr:05X}"
        assert key not in self.native
        self.native.add(key)
        self._experiment_breakpoints[key] = dict(address=deepcopy(address), access="x", length=1)
        return dict(breakpoint_id=key, backend=self.backend_name, run=self.run_id)

    def delete_breakpoint(self, key):
        self.deletes.append(key)
        if key == self.fail_delete:
            raise TimeoutError("deletion")
        self.native.remove(key)
        del self._experiment_breakpoints[key]
        return dict(deleted=key, backend=self.backend_name, run=self.run_id)


def test_roundtrip_preserves_foreign_points():
    session, owned = Session(), []
    original = session._experiment_breakpoints.copy()
    assert arm_points(session, [0, 0xfffff], owned) is None
    assert owned == [dict(callsite=0, breakpoint_id="00000"), dict(callsite=0xfffff, breakpoint_id="FFFFF")]
    assert cleanup_points(session, owned) is None
    assert not owned and not session._z_point_owners
    assert session.deletes == ["FFFFF", "00000"]
    assert session.native == set(original)
    assert all(session._experiment_breakpoints[k] is v for k, v in original.items())


@pytest.mark.parametrize("addresses", [[], list(range(17)), [1, 1], [True], [1, -1], [1, 0x100000],
                                       [1, 0xaa], [1, 0xc3], [[1]]])
def test_preflight_entire_batch(addresses):
    session = Session()
    with pytest.raises(ValueError):
        arm_points(session, addresses, [])
    assert not session.adds and not session.deletes


@pytest.mark.parametrize("mode", ["unknown", "operator", "closed", "disabled", "access"])
def test_refusals(mode):
    session = Session()
    if mode == "unknown":
        session.native.add("00FFF")
    elif mode == "operator":
        session._hooks.clear()
    elif mode == "closed":
        session.closed = True
    elif mode == "disabled":
        session.metadata["capabilities"]["breakpoints"] = False
    else:
        session._access_points = {"access:1": {}}
    with pytest.raises(ValueError):
        arm_points(session, [1, 0xaa] if mode == "operator" else [1], [])
    assert not session.adds and not session.deletes


@pytest.mark.parametrize("change", ["same_id", "hook", "copy", "probe", "run"])
def test_reject_recycled_or_foreign_points(change):
    session, owned = Session(), []
    arm_points(session, [1], owned)
    if change == "same_id":
        registry = session._experiment_breakpoints
        registry["00001"] = deepcopy(registry["00001"])
    elif change == "hook":
        session._hooks["00001"] = {}
    elif change == "copy":
        owned = deepcopy(owned)
    elif change == "probe":
        session.probe = object()
    else:
        session.run_id = "other"
    with pytest.raises(RuntimeError, match="00001"):
        cleanup_points(session, owned)
    assert owned and not session.deletes


def test_insertion_failure_rolls_back_confirmed_only():
    session, owned = Session(), []
    session.fail_add = 2
    with pytest.raises(TimeoutError, match="insertion"):
        arm_points(session, [1, 2, 3], owned)
    assert session.adds == [1, 2]
    assert session.deletes == ["00001"]
    assert not owned


def test_ambiguous_removal_retains_record_without_replay():
    session, owned = Session(), []
    session.fail_add = 3
    session.fail_delete = "00002"
    with pytest.raises(RuntimeError, match="00002"):
        arm_points(session, [1, 2, 3], owned)
    assert owned == [dict(callsite=2, breakpoint_id="00002")]
    with pytest.raises(RuntimeError, match="uncertain"):
        cleanup_points(session, owned)
    assert session.deletes == ["00002", "00001"]


def test_owner_changes_during_inventory():
    session, owned = Session(), []
    arm_points(session, [1], owned)
    inventory = session._native_control_ids

    def changed():
        session.probe = object()
        return inventory()

    session._native_control_ids = changed
    with pytest.raises(RuntimeError, match="owner changed"):
        cleanup_points(session, owned)
    assert owned and not session.deletes


def test_false_acknowledgement_cannot_claim_operator_id():
    session, owned = Session(), []
    insert = session.breakpoint

    def misleading(address):
        if address["offset"] == 2:
            return dict(breakpoint_id="000AA", run=session.run_id, backend=session.backend_name)
        return insert(address)

    session.breakpoint = misleading
    with pytest.raises(ValueError, match="Unconfirmed"):
        arm_points(session, [1, 2], owned)
    assert not owned and session.deletes == ["00001"]
    assert "000AA" in session.native
