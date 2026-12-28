"""Public DOS edit refusals and whole-script shape checks without an emulator."""
import json
from types import SimpleNamespace

import pytest

from fdisbull.cli import respond
from fdisbull.debugger import DebugSession, DebugWorkspace
from fdisbull.project import Project
from support.qemu_dos_fixture import boot_fixture


def _request(workspace, database, method, **params):
    message = dict(id=37, method=method, params=dict(project=str(database), **params))
    reply = respond(json.loads(json.dumps(message)), debugger=workspace)
    assert reply["id"] == 37
    return json.loads(json.dumps(reply, allow_nan=False))


@pytest.mark.parametrize("op,params,reason", [
    ("write-memory", dict(address=0x5000, data_hex="2900", expected_hex="0700"), "use a DOS RAM layer"),
    ("write-registers", dict(registers={"eax": dict(expected=0x1357, value=0x1234)}), "use a DOS state fork"),
])
def test_legacy_dos_write_routes_refuse_before_io(tmp_path, op, params, reason):
    # Same unlaunched, retained context pattern as test_paired_tracking_lifetime.
    def forbidden(*args, **kwargs):
        pytest.fail("A refused DOS write reached the backend or published a script")

    session = DebugSession.__new__(DebugSession)
    session.project = SimpleNamespace(path=(tmp_path / "legacy.fdb").resolve(), meta={"format": "COM"})
    session.run_id, session.session_id, session.closed = "owned", "legacy", False
    session.metadata = dict(backend="dosbox")
    session.rpc = SimpleNamespace(call=forbidden)
    session._artifact = forbidden
    workspace = DebugWorkspace()
    workspace.sessions[session.run_id] = session

    def refuse(method, expected, *, kind="ValueError", **args):
        reply = _request(workspace, session.project.path, method, run=session.run_id, **args)
        assert reply["ok"] is False and "result" not in reply
        assert reply["error"]["type"] == kind and expected in reply["error"]["message"]

    try:
        method = "debug-" + op
        assert session.contexts()["selected"] == "dos-cpu"
        refuse(method, reason, **params)
        refuse(method, reason, context="dos-cpu", **params)
        refuse(method, "Unknown execution context", context="process", **params)
        refuse(method, "unexpected keyword argument", kind="TypeError",
               context="dos-cpu", force=True, **params)
        script = dict(format="fdisbull-script-1", steps=[dict(op="registers"), dict(op=op, **params)])
        refuse("debug-script", "Unsupported operations for this backend: " + op,
               context="dos-cpu", script=script)
        refuse("debug-script", "Script backend differs", context="dos-cpu",
               script=dict(script, backend="qemu-dos"))
        assert workspace.sessions == {session.run_id: session} and not session.closed
    finally:
        workspace.sessions.clear()


def test_machine_write_script_signature_rejection_is_atomic(tmp_path):
    image, symbols = boot_fixture()
    path = tmp_path / "fixture.img"
    path.write_bytes(image)
    database = tmp_path / "boot.fdb"
    with Project.create(database, path, arch="x86", bits=32, base=0x7c00, entry=0x7c00):
        pass
    workspace = DebugWorkspace()
    memory = dict(op="write-memory", address=symbols["counter"], data_hex="2900", expected_hex="0700")
    registers = dict(op="write-registers", registers={"eax": dict(expected=0x1357, value=0x1234)})
    invalid = [
        ({k: v for k, v in memory.items() if k != "expected_hex"}, "expected_hex"),
        (dict(op="write-registers"), "registers"),
        (dict(memory, force=True), "force"),
        (dict(registers, space="physical"), "space"),
    ]
    try:
        for i, (malformed, field) in enumerate(invalid):
            program = dict(format="fdisbull-script-1", backend="qemu-dos",
                           steps=[memory, registers, malformed])
            reply = _request(workspace, database, "debug-save-script", name=f"bad-{i}.json", script=program)
            assert reply["ok"] is False and "result" not in reply
            assert reply["error"]["type"] == "TypeError" and field in reply["error"]["message"]
        with Project(database) as reopened:
            assert reopened.debug_scripts()["scripts"] == [] and reopened.debug_runs()["runs"] == []
        valid = dict(format="fdisbull-script-1", backend="qemu-dos", steps=[memory, registers])
        accepted = _request(workspace, database, "debug-save-script", name="valid.json", script=valid)
        assert accepted["ok"] is True, accepted
        with Project(database) as reopened:
            row, = reopened.debug_scripts()["scripts"]
            assert row["id"] == accepted["result"]["script_id"]
            assert row["sha256"] == accepted["result"]["sha256"]
            assert reopened.debug_runs()["runs"] == []
        assert path.read_bytes() == image and not workspace.sessions
    finally:
        workspace.close()
