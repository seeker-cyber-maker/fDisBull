"""Guarded live JSON and persisted machine writes on one authored boot image."""
import hashlib
import json

from fdisbull.cli import respond
from fdisbull.debugger import DebugWorkspace
from fdisbull.project import Project
from support.dos_process_fixture import digest
from support.qemu_dos_fixture import boot_fixture
from test_qemu_dos_native import create_boot_project, selected_qemu


def test_guarded_machine_writes_via_json_and_saved_script(tmp_path, record_property):
    executable, options = selected_qemu()
    original, symbols = boot_fixture()
    binary, actual, project = create_boot_project(tmp_path)
    with project:
        assert actual == symbols and binary.read_bytes() == original
        database = project.path
    workspace = DebugWorkspace()
    saved = {}
    reports = []

    def request(method, **params):
        query = dict(id=19, method=method, params=dict(project=str(database), **params))
        reply = respond(json.loads(json.dumps(query)), debugger=workspace)
        assert reply["id"] == 19
        return json.loads(json.dumps(reply, allow_nan=False))

    def call(method, **params):
        reply = request(method, **params)
        assert reply["ok"] is True, reply.get("error")
        return reply["result"]

    def observe():
        assert call("debug-status", **live)["state"] == "stopped"
        regs = call("debug-registers", **live)
        assert regs["context"] == "machine" and int(regs["linear_pc"], 16) == symbols["loop"]
        counter = call("debug-memory", address=symbols["counter"], length=2, space="physical", **live)
        assert counter["context"] == "machine"
        return regs["registers"], counter["hex"]

    def execute(name, operations):
        program = dict(format="fdisbull-script-1", backend="qemu-dos", steps=operations)
        row = call("debug-save-script", name=name, script=program)
        saved[row["script_id"]] = row["sha256"]
        report = call("debug-script", script_id=row["script_id"], timeout_ms=15000, **live)
        assert report["run"] == live["run"] and report["script_sha256"] == row["sha256"]
        assert report["requested_steps"] == len(operations)
        reports.append(report["artifact"])
        return report

    owner = None
    try:
        run = call("debug-launch", executable=executable, game_dir=str(tmp_path), **options)["run"]
        owner = workspace.sessions[run].vm.process
        live = dict(run=run, context="machine")
        point = call("debug-breakpoint", address=symbols["loop"], **live)["breakpoint_id"]
        stopped = call("debug-run", timeout_ms=15000, **live)
        assert stopped["outcome"] == "breakpoint"
        assert stopped["session"]["stop_reason"]["breakpoint_ids"] == [point]
        call("debug-delete-breakpoint", breakpoint_id=point, **live)
        bank, counter = observe()
        reg = "rax" if "rax" in bank else "eax"
        assert int(bank[reg], 16) == 0x1357 and counter == "0700"

        def ram(expected, value):
            return dict(address=symbols["counter"], space="physical", expected_hex=expected, data_hex=value)

        def cpu(expected, value):
            return dict(registers={reg: dict(expected=expected, value=value)})

        for op, args, message in (
            ("write-memory", ram("0800", "2900"), "Machine memory guard differs"),
            ("write-registers", cpu(0x1356, 0x1234), "Machine register guard differs"),
        ):
            refusal = request("debug-" + op, **live, **args)
            assert refusal["ok"] is False
            assert refusal["error"] == dict(type="DebuggerError", message=message)
            assert observe() == (bank, counter)

        changed = call("debug-write-memory", **live, **ram("0700", "2900"))
        assert (changed["before_hex"], changed["after_hex"]) == ("0700", "2900")
        assert observe() == (bank, "2900")
        edited = call("debug-write-registers", **live, **cpu(0x1357, 0x1234))
        changed_bank, changed_counter = observe()
        assert edited["registers"] == changed_bank and int(changed_bank[reg], 16) == 0x1234
        assert changed_counter == "2900"

        restore_ram = dict(op="write-memory", **ram("2900", "0700"))
        restore_cpu = dict(op="write-registers", **cpu(0x1234, 0x1357))
        # Each suffix would succeed and visibly change state if mistakenly dispatched.
        for stale, suffix, message in (
            (dict(op="write-memory", **ram("0700", "9900")), restore_cpu, "Machine memory guard differs"),
            (dict(op="write-registers", **cpu(0x1357, 0x7777)), restore_ram, "Machine register guard differs"),
        ):
            report = execute(stale["op"] + "-stale.json", [
                dict(op="memory", address=symbols["counter"], length=2), stale, suffix])
            assert report["ok"] is False and report["completed_steps"] == 1
            first, failed = report["steps"]
            assert first["ok"] and first["result"]["hex"] == "2900"
            assert failed["ok"] is False and failed["op"] == stale["op"]
            assert failed["error"] == report["error"] == dict(
                index=1, op=stale["op"], type="DebuggerError", message=message)
            assert observe() == (changed_bank, changed_counter)

        report = execute("restore.json", [restore_cpu, restore_ram, dict(op="registers"),
                                           dict(op="memory", address=symbols["counter"], length=2)])
        assert report["ok"] and report["completed_steps"] == 4 and report["error"] is None
        cpu_write, ram_write, cpu_read, ram_read = [step["result"] for step in report["steps"]]
        assert cpu_write["registers"] == cpu_read["registers"] == bank
        assert ram_write["before_hex"] == "2900"
        assert ram_write["after_hex"] == ram_read["hex"] == counter
        assert observe() == (bank, counter)
        assert call("debug-stop", run=run)["process_reaped"]
    finally:
        workspace.close()
    assert owner is not None and owner.poll() == 0 and not workspace.sessions
    assert binary.read_bytes() == original
    with Project(database) as reopened:
        assert {row["id"]: row["sha256"] for row in reopened.debug_scripts()["scripts"]} == saved
        assert len(set(reports)) == 3
        for i, artifact in enumerate(reports):
            path = tmp_path / f"result-{i}.json"
            reopened.debug_export(artifact, path)
            stored = json.loads(path.read_bytes())
            assert stored["run"] == run and stored["script_sha256"] in saved.values()
            assert stored["ok"] is (i == 2)
            assert stored["completed_steps"] == (4 if i == 2 else 1)
            assert len(stored["steps"]) == (4 if i == 2 else 2)
    record_property("source_sha256", hashlib.sha256(original).hexdigest())
    record_property("qemu_sha256", digest(executable))
    record_property("guarded_register", reg)
    record_property("counter_hex", "0700,2900,0700")
    record_property("stale_refusals", 4)
    record_property("reopened_reports", len(reports))
    record_property("owner_returncode", owner.returncode)
