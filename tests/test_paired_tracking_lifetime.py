"""Public stopped-source tracking, tested without a native process."""
import base64
from copy import deepcopy
import hashlib
import json
import threading
from types import SimpleNamespace

import pytest

from fdisbull.cli import public_addresses, respond
from fdisbull.debugger import DebugSession, DebugWorkspace, _attach_runtime_tracking
from fdisbull.dosbox_rpc import DebuggerError
from fdisbull.project import Project
from fdisbull.qemu_dos_process import QemuDOSProcessSession
from fdisbull.qemu_session_revision import SessionRevision
from fdisbull.runtime_tracking import AutomaticRuntimeTracker
from native_fixture import WAIT_FOR_DOS_VIDEO
from test_runtime_mapping_snapshots import capture


# Allow six BIOS ticks before the first checkpoint. Only registers change.
# MOV AX,1234h / MOV BX,5678h / INC BX / MOV AX,4C25h / INT 21h.
PROGRAM = WAIT_FOR_DOS_VIDEO + bytes.fromhex("b83412 bb7856 43 b8254c cd21")
SAVED_IP = 0x100 + len(WAIT_FOR_DOS_VIDEO) + 3
NEXT_IP = SAVED_IP + 4
SOURCE_HASH = hashlib.sha256(PROGRAM).hexdigest()
FOREIGN_RUN = "Live run not owned by this server; use debug-runs for saved history"
NO_TRACKER = {"enabled": False, "state": "not-attached"}


def request(workspace, database, method, **params):
    message = {"id": 7, "method": method, "params": {"project": str(database), **params}}
    reply = json.loads(json.dumps(respond(message, debugger=workspace), allow_nan=False))
    assert reply["id"] == 7
    return reply


def success(workspace, database, method, **params):
    reply = request(workspace, database, method, **params)
    assert reply["ok"] is True, reply
    return reply["result"]


def refused(workspace, database, method, why, *, kind="ValueError", **params):
    reply = request(workspace, database, method, **params)
    assert reply["ok"] is False
    assert reply["error"] == {"type": kind, "message": why}


def diagnostics(workspace, session, *, qemu):
    """Read both public paths and mutate only the returned Python copy."""
    db, run = session.project.path, session.run_id
    selected = "machine" if qemu else "dos-cpu"
    initial = session.tracking_status()
    expected = deepcopy(initial)
    for params in ({}, {"context": selected}):
        assert success(workspace, db, "debug-tracking", run=run, **params) == public_addresses(expected)
    if initial.get("sources"):
        initial["sources"][0]["source"].clear()
    initial["state"] = "discarded caller copy"
    assert session.tracking_status() == expected
    return expected


def check_routes(workspace, session, *, qemu):
    db, run = session.project.path, session.run_id
    before = session.tracking_status()
    refused(workspace, db, "debug-tracking", FOREIGN_RUN, run=run + "-foreign")
    refused(workspace, db.with_name("other.fdb"), "debug-tracking", FOREIGN_RUN, run=run)
    refused(workspace, db, "debug-tracking",
            "This session owns only the machine context" if qemu else "Unknown execution context",
            run=run, context="unavailable")
    assert session.tracking_status() == before


def dos_mapping(session, status):
    assert status["state"] == "qualified-stopped-bindings", status
    assert status["enabled"] and not status["closed"] and not status["fenced"]
    assert status["lifetime_qualification"] == "owned-dos-launch"
    assert status["errors"]["count"] == 0 and status["observations"] > 0
    assert status["executables_modified"] is False
    source, = status["sources"]
    assert source["identity"]["provider"] == "owned-dos-launch"
    assert source["identity"]["native_session_id"] == session.session_id
    assert source["identity"]["source_sha256"] == SOURCE_HASH
    assert source["source"]["format"] == "COM"
    assert source["source"]["project_source_sha256"] == source["source"]["carrier_sha256"] == SOURCE_HASH
    assert source["source"]["version_sha256"] == session.version["sha256"]
    task = source["task"]
    assert status["task_incarnations"] == [task]
    mapping = session.project.runtime_mappings(task)
    assert mapping["task"]["run"] == session.run_id and mapping["task"]["ended"] is None
    assert mapping["task"]["capture_epoch"]
    assert mapping["count"] == status["current_bindings"] == source["binding_count"] > 0
    assert {row["id"] for row in mapping["bindings"]} == set(source["bindings"])
    assert sum(row["length"] for row in mapping["bindings"]) == len(PROGRAM)
    return task, mapping["at"], set(source["bindings"])


def retired(project, previous):
    task, at, handles = previous
    now = project.runtime_mappings(task)
    assert now["count"] == 0 and now["task"]["ended"] is not None
    old = project.runtime_mappings(task, at=at)
    assert {item["id"] for item in old["bindings"]} == handles


def test_dosbox_dispatch_invalidates_before_rpc_and_retires_before_load(tmp_path):
    source = tmp_path / "TRACK.COM"
    source.write_bytes(PROGRAM)
    with Project.create(tmp_path / "track.fdb", source, image="com") as project:
        debug = DebugSession.__new__(DebugSession)
        debug.project, debug.version, debug.run_id = project, project.version(), "host-tracking"
        debug.session_id, debug.closed = "authored", False
        debug.static_base, debug.runtime_base, debug.expected = 0x10100, 0x21100, PROGRAM
        debug.metadata = dict(source_sha256=SOURCE_HASH, capabilities={"lifecycle": {"dos_guest_exit": True}})
        with project.transaction(True):
            project.db.execute("INSERT INTO debug_runs VALUES (?,?,?,?,?,?)",
                               (debug.run_id, 1, "host", None, "stopped", "{}"))
        ip = 0x100
        seen = []

        def registers():
            return dict(cpu_mode="real", segments={"cs": "0x2100"}, instruction_pointer=hex(ip))

        def snapshot(address, *, length, task_id, name):
            offset = address - debug.runtime_base
            data = PROGRAM[offset:offset+length]
            return {"artifact": capture(project, data, run=debug.run_id, start=address, task=task_id,
                                         epoch=debug._runtime_epoch)}

        def rpc(method, params, **options):
            seen.append(method)
            if method == "memory.read":
                offset = int(params["address"]["offset"], 16) - debug.runtime_base
                data = PROGRAM[offset:offset+params["length"]]
                assert len(data) == params["length"]
                return {"data_base64": base64.b64encode(data).decode()}
            if method in ("execution.continue", "state.load"):
                status = debug.tracking_status()
                assert status["state"] == "invalidated-before-execution"
                assert not status["current_bindings"] and not status["sources"]
                assert not project.runtime_mappings(initial[0])["bindings"]
                assert status["task_incarnations"] == ([initial[0]] if method == "execution.continue" else [])
                return {}
            assert method == "execution.wait"
            return dict(state="stopped", running=False)

        debug.registers, debug.memory_snapshot = registers, snapshot
        debug.rpc = SimpleNamespace(lock=threading.RLock(), call=rpc)
        workspace = DebugWorkspace()
        workspace.sessions[debug.run_id] = debug
        _attach_runtime_tracking(debug)
        calls = list(seen)
        initial = dos_mapping(debug, diagnostics(workspace, debug, qemu=False))
        check_routes(workspace, debug, qemu=False)
        assert seen == calls
        debug.call("execution.continue")
        ip = SAVED_IP
        debug.call("execution.wait")
        current = dos_mapping(debug, diagnostics(workspace, debug, qemu=False))
        assert current[0] == initial[0] and current[2].isdisjoint(initial[2])
        debug.call("state.load")
        retired(project, current)
        debug._automatic_runtime_tracker.close("fixture complete")
        debug.closed = True
        assert diagnostics(workspace, debug, qemu=False)["closed"]
        with pytest.raises(DebuggerError, match="^Debugger session is closed$"):
            debug.call("session.status")
        workspace.sessions.clear()


def unavailable(*args, **kwargs):
    pytest.fail("Retained diagnostics attempted native I/O")


@pytest.mark.parametrize("attached", [False, True])
def test_quarantined_qemu_diagnostics_preserve_revision_and_refuse_control(tmp_path, attached):
    debug = QemuDOSProcessSession.__new__(QemuDOSProcessSession)
    debug.run_id, debug.closed = "recorded", True
    debug.metadata = {"backend": "qemu-dos"}
    debug.project = SimpleNamespace(path=tmp_path / "offline.fdb")
    debug.vm = SimpleNamespace(
        context=debug, lock=threading.RLock(), session_revision=SessionRevision(),
        process=SimpleNamespace(poll=unavailable), close=unavailable,
        qmp=SimpleNamespace(call=unavailable, socket=object()),
        gdb=SimpleNamespace(registers=unavailable, socket=object()),
        _fdisbull_control_quarantine="authored cleanup uncertainty")
    debug._process = dict(state="observation_failed", machine_closed=True,
                          capture_epoch="recorded:process:2", source_mapping={"live": False, "live_ranges": []})
    if attached:
        # A retained tracker is permitted here. An ordinary DOS process does
        # not attach one. Never create artificial coverage in the native case.
        tracker = debug._automatic_runtime_tracker = AutomaticRuntimeTracker(debug)
        tracker.close("offline owner")
    workspace = DebugWorkspace()
    workspace.sessions[debug.run_id] = debug
    revision = debug.vm.session_revision.snapshot()
    refused(workspace, debug.project.path, "debug-tracking",
            "MachineContext.tracking_status() got an unexpected keyword argument 'write'",
            kind="TypeError", run=debug.run_id, write=True)
    check_routes(workspace, debug, qemu=True)
    state = diagnostics(workspace, debug, qemu=True)
    if attached:
        assert state["closed"] and state["state"] == "closed" and state["current_bindings"] == 0
    else:
        assert state == NO_TRACKER
    copy = debug.dos_process_info()
    copy["source_mapping"]["live"] = True
    assert not debug.dos_process_info()["source_mapping"]["live"]
    why = "Machine controls are quarantined after authored cleanup uncertainty"
    refused(workspace, debug.project.path, "debug-registers", why, kind="DebuggerError", run=debug.run_id)
    assert debug.vm.session_revision.snapshot() == revision
    assert diagnostics(workspace, debug, qemu=True) == state
    workspace.sessions.clear()
    refused(workspace, debug.project.path, "debug-tracking", FOREIGN_RUN, run=debug.run_id)


def test_dosbox_absent_tracker_reports_unavailability_without_native_dispatch(tmp_path):
    debug = DebugSession.__new__(DebugSession)
    debug.run_id, debug.closed, debug.session_id = "retained", True, "owned"
    debug.project = SimpleNamespace(path=tmp_path / "retained.fdb", meta={"format": "COM"})
    debug.rpc = SimpleNamespace(lock=threading.RLock(), call=unavailable)
    workspace = DebugWorkspace()
    workspace.sessions[debug.run_id] = debug
    check_routes(workspace, debug, qemu=False)
    assert diagnostics(workspace, debug, qemu=False) == {
        "state": "not-available", "enabled": False, "current_bindings": 0,
        "reason": "automatic source tracking is unavailable for this session",
    }
    refused(workspace, debug.project.path, "debug-tracking",
            "DebugSession.tracking_status() got an unexpected keyword argument 'write'",
            kind="TypeError", run=debug.run_id, write=True)
    workspace.sessions.clear()
