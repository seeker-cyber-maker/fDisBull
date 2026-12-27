"""Paired single CALL-over using Python, JSON and a saved script.

The three file-backed counters distinguish a callee interruption from an
ordinary return and from a subsequent caller step. Neither backend needs to
write guest memory through the debugger.
"""
from contextlib import ExitStack
import hashlib
import json
import os
import shutil
import struct

import pytest

from fdisbull.cli import public_addresses, respond
from fdisbull.debugger import DebugWorkspace
from fdisbull.project import Project
from support.dos_process_fixture import BASELINE_CONFIG, assemble, digest, prepare_dos_baseline
from test_qemu_dosbox_parity_native import (
    _ip, _native_inputs, _owned_process, _qemu_launch_options, _word,
)


ASSEMBLY = """
bits 16
org 100h
    call near callee         ; 0100
    inc word [caller]        ; 0103
    jmp short $              ; 0107
    times 10h-($-$$) db 90h
callee:
    inc word [entered]       ; 0110
    inc word [continued]     ; 0114, user breakpoint before the write
    ret
    times 30h-($-$$) db 0
entered:   dw 0
continued: dw 0
caller:    dw 0
"""
# Fix the oracle independently of the assembler and either debugger's decoder.
PROGRAM = (bytes.fromhex("e80d00 ff063401 ebfe").ljust(0x10, b"\x90")
           + bytes.fromhex("ff063001 ff063201 c3")).ljust(0x36, b"\0")


@pytest.fixture(scope="module", autouse=True)
def require_public_call(request):
    if os.environ.get("FDISBULL_REQUIRE_PAIRED_PUBLIC_CALL") != "1":
        pytest.skip("Requires the separately selected paired public CALL fixture")
    assert os.environ.get("FDISBULL_REQUIRE_QEMU_DOS_OS") == "1"
    assert request.config.getoption("--require-native")
    assert request.config.option.maxfail == 1
    assert not getattr(request.config.option, "numprocesses", None)


@pytest.fixture
def parity_inputs(tmp_path):
    runtime = _native_inputs()
    runtime["boot_sha256"] = digest(runtime["boot_image"])
    # Skip FreeDOS's optional startup-key wait on this private virtual-clock
    # fixture. Keep the normal 15 s boot deadline and the program unchanged.
    runtime["boot"] = prepare_dos_baseline(
        runtime["boot_image"], tmp_path / "paired-dos-baseline.img", runtime["mcopy"],
        config=b"SWITCHES=/F\r\n" + BASELINE_CONFIG)
    assert digest(runtime["boot_image"]) == runtime["boot_sha256"]
    return runtime


def _position(registers, entry):
    for name in ("cs", "ds", "ss"):
        assert _word(registers, name) == _word(entry, name)
    depth = _word(entry, "sp", "esp", "rsp") - _word(registers, "sp", "esp", "rsp")
    return _ip(registers), depth


def _check_over(result, entry, qemu, operator):
    """The private return breakpoint alone is insufficient evidence of a return."""
    returned = operator is None
    assert result["mode"] == "over" and result["timed_out"] is False
    if qemu:
        assert result["format"] == "fdisbull-machine-step-over-1"
        assert result["kind"] == "call" and result["count"] == 1
        assert result["step_over_completed"] is returned
        assert result["control"]["released"] is True
        temporary = result["control"]["breakpoint_id"]
        native = result["native_result"]
        assert native["outcome"] == result["outcome"] == "breakpoint"
        assert native["breakpoints"] == [temporary if returned else operator]
        registers = native["registers"]
    else:
        assert result["backend"] == "dosbox" and result["requested_steps"] == 1
        assert result["completed"] is returned and result["steps"] == int(returned)
        assert result["outcome"] == ("step" if returned else "breakpoint")
        assert result["return_point"]["released_by"] == "breakpoints.delete"
        temporary = result["return_point"]["breakpoint_id"]
        assert result["stop_reason"]["kind"] == "breakpoint"
        assert result["stop_reason"]["breakpoint_id"] == (temporary if returned else operator)
        registers = result["registers"]
    assert temporary and temporary != operator
    position = _position(registers, entry)
    assert position == ((0x103, 0) if returned else (0x114, 2))
    return position


def _script_results(report, saved, interrupted):
    assert report["script_sha256"] == saved["sha256"]
    assert report["requested_steps"] == 2 and report["ok"] is (not interrupted)
    rows = report["steps"]
    if interrupted:
        assert report["completed_steps"] == 0 and len(rows) == 1
        assert report["error"]["index"] == 0 and rows[0]["ok"] is False
    else:
        assert report["completed_steps"] == len(rows) == 2
        assert report["error"] is None and all(row["ok"] for row in rows)
    return rows[0]["result"], None if interrupted else rows[1]["result"]


def _points(debug):
    rows = debug.call("breakpoints.list")["breakpoints"]
    points = {row["breakpoint_id"]: (row["kind"], row["address"], row.get("enabled", True))
              for row in rows}
    assert len(points) == len(rows)
    return points


def _exercise(debug, invoke, qemu, interrupted, saved):
    def call(operation, **params):
        if invoke is None:
            return getattr(debug, operation)(**params)
        return invoke("debug-" + operation.replace("_", "-"), run=debug.run_id, **params)

    entry = call("registers")
    cs = _word(entry, "cs")
    assert _ip(entry) == 0x100 and cs == _word(entry, "ss") == _word(entry, "ds")
    # DOSBox-X public addresses are source-relative. QEMU sees the live PSP.
    base = 16 * (cs if qemu else call("status")["mapping"]["static_load_segment"])

    def state():
        position = _position(call("registers"), entry)
        data = bytes.fromhex(call("memory", address=base + 0x130, length=6)["hex"])
        return position, struct.unpack("<HHH", data)

    assert state() == ((0x100, 0), (0, 0, 0))
    initial = _points(debug)
    operator = call("breakpoint", address=base + 0x114)["breakpoint_id"] if interrupted else None
    armed = _points(debug)
    if interrupted:
        assert operator and set(armed) - set(initial) == {operator}
        assert armed[operator][0] == "execution" and armed[operator][2] is True
    report = None
    if saved:
        report = call("script", script_id=saved["script_id"], timeout_ms=12000)
        over, suffix = _script_results(report, saved, interrupted)
    else:
        over = call("step", mode="over", timeout_ms=5000)
        suffix = None
    first = _check_over(over, entry, qemu, operator)
    assert _points(debug) == armed
    if not interrupted and not saved:
        assert state() == (first, (1, 1, 0))
        suffix = call("step", mode="into", timeout_ms=5000)
    if suffix is not None:
        assert suffix["outcome"] == "step" and suffix["timed_out"] is False
        assert _position(suffix["registers"], entry) == (0x107, 0)
    final = state()
    assert final == (((0x114, 2), (1, 0, 0)) if interrupted else ((0x107, 0), (1, 1, 1)))
    if interrupted:
        call("delete_breakpoint", breakpoint_id=operator)
    assert _points(debug) == initial
    return dict(first=first, final=final), report


def _verify_persistence(database, run, saved, report):
    with Project(database) as project:
        assert project.meta["source_sha256"] == hashlib.sha256(PROGRAM).hexdigest()
        runs = project.debug_runs()["runs"]
        assert len(runs) == 1 and runs[0]["id"] == run and runs[0]["ended"]
        assert runs[0]["state"] == "exited"
        if saved:
            scripts = project.debug_scripts()["scripts"]
            assert len(scripts) == 1 and scripts[0]["id"] == saved["script_id"]
            assert scripts[0]["sha256"] == saved["sha256"] == report["script_sha256"]
            row = project.db.execute(
                "SELECT data,sha256 FROM debug_artifacts WHERE run=? AND id=? AND kind='script-result'",
                (run, report["artifact"])).fetchone()
            data = bytes(row["data"])
            assert hashlib.sha256(data).hexdigest() == row["sha256"]
            assert public_addresses(json.loads(data)) == {k: v for k, v in report.items() if k != "artifact"}


def _observe(directory, runtime, route, qemu, interrupted):
    game = directory / "game"
    game.mkdir(parents=True)
    source = game / "PUBLIC.COM"
    source.write_bytes(PROGRAM)
    database = directory / "public.fdb"
    with Project.create(database, source, image="com") as project:
        project.analyze(max_instructions=32)
    options = dict(_qemu_launch_options(runtime), qemu_clock="virtual", qemu_retrace="precise") if qemu else {"backend": "dosbox"}
    options.update(executable=str(runtime["qemu" if qemu else "dosbox"]), game_dir=str(game))
    owner = saved = invoke = None
    try:
        with ExitStack() as stack:
            if route == "python":
                project = stack.enter_context(Project(database))
                debug = stack.enter_context(project.debugger(**options))
            else:
                workspace = DebugWorkspace()
                stack.callback(workspace.close)

                def invoke(method, **params):
                    request = dict(method=method, params=dict(project=str(database), **params))
                    reply = json.loads(json.dumps(respond(request, debugger=workspace), allow_nan=False))
                    assert reply["ok"], reply
                    return reply["result"]

                if route == "saved":
                    script = dict(format="fdisbull-script-1", steps=[
                        dict(op="step", mode="over", timeout_ms=5000),
                        dict(op="step", mode="into", timeout_ms=5000)])
                    if qemu:
                        script["backend"] = "qemu-dos"
                    saved = invoke("debug-save-script", name="public-call.json", script=script)
                launch = invoke("debug-launch", **options)
                debug = workspace.sessions[launch["run"]]
            owner = _owned_process(debug, qemu=qemu)
            run = debug.run_id
            observation, report = _exercise(debug, invoke, qemu, interrupted, saved)
            assert _owned_process(debug, qemu=qemu) is owner and owner.poll() is None
            if invoke is not None:
                closed = invoke("debug-stop", run=run)
                assert closed["closed"] is True and closed["process_reaped"] is True
    finally:
        if owner is not None:
            assert owner.poll() is not None
        assert source.read_bytes() == PROGRAM
        assert digest(runtime["boot_image"]) == runtime["boot_sha256"]
        assert digest(runtime["boot"]["image"]) == runtime["boot"]["prepared_sha256"]
    _verify_persistence(database, run, saved, report)
    return observation


@pytest.mark.parametrize("route", ["python", "json", "saved"])
@pytest.mark.parametrize("interrupted", [False, True], ids=["return", "operator"])
def test_paired_public_call(tmp_path, parity_inputs, route, interrupted):
    nasm = os.environ.get("NASM") or shutil.which("nasm")
    assert nasm, "The paired CALL fixture requires NASM"
    assert assemble(tmp_path, "public-call", ASSEMBLY, nasm) == PROGRAM
    dosbox = _observe(tmp_path / "dosbox", parity_inputs, route, False, interrupted)
    qemu = _observe(tmp_path / "qemu", parity_inputs, route, True, interrupted)
    assert dosbox == qemu
