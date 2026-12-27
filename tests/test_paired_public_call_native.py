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
    _exit_code, _ip, _native_inputs, _owned_process, _qemu_launch_options, _word,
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


# Set VGA mode 13h, query it, store AX, then exit with code 37. The
# initial sentinel distinguishes observing the query from executing its store.
VIDEO = bytes.fromhex("b81300 cd10 b8000f cd10 a33001 b8254c cd21").ljust(0x30, b"\x90") + b"\xff\xff"


def _video_case(directory, runtime, qemu, route):
    game = directory / "game"
    game.mkdir(parents=True)
    if route == "mz":
        from test_dos_loader import mz_file
        # A relocated MOV loads DS with the code segment for the AX store.
        # SS is intentionally different from both CS and the PSP.
        module = bytes(0xFB) + bytes.fromhex("b80000 8ed8") + VIDEO
        program = mz_file(module, relocations=[(0xFC, 0)], ip=0xFB, ss=0x40,
                          sp=0x1000, minalloc=0x140)
        binary = game / "VIDEO.EXE"
    else:
        program = VIDEO
        binary = game / "VIDEO.COM"
    binary.write_bytes(program)
    database = directory / "video.fdb"
    options = (dict(_qemu_launch_options(runtime), qemu_clock="virtual", qemu_retrace="precise")
               if qemu else {"backend": "dosbox"})
    executable = runtime["qemu" if qemu else "dosbox"]
    owner = None
    try:
        with Project.create(database, binary, image="mz" if route == "mz" else "com") as project:
            project.analyze(max_instructions=24)
            with project.debugger(str(executable), game, **options) as debug:
                owner = _owned_process(debug, qemu=qemu)
                if route == "mz":
                    initial = debug.registers()
                    assert _ip(initial) == 0xFB
                    assert _word(initial, "ss") == _word(initial, "cs") + 0x40
                    assert _word(initial, "ds") != _word(initial, "cs")
                    debug.step()
                    assert _word(debug.registers(), "eax", "rax") == _word(initial, "cs")
                    debug.step()
                    assert _word(debug.registers(), "ds") == _word(initial, "cs")
                if route == "operator":
                    result = _interrupt_video_step(debug)
                else:
                    result = _video_steps(debug, qemu, route)
                assert _owned_process(debug, qemu=qemu) is owner
                return result
    finally:
        if owner is not None:
            assert owner.poll() == 0
        assert binary.read_bytes() == program
        assert digest(runtime["boot_image"]) == runtime["boot_sha256"]
        assert digest(runtime["boot"]["image"]) == runtime["boot"]["prepared_sha256"]


def _interrupt_video_step(debug):
    # Stop before the BIOS executes its first instruction. Save the step
    # result to prove that a script does not resume through the user stop.
    entry = debug.registers()
    debug.step()
    vector = bytes.fromhex(debug.memory(0x40, space="physical", length=4)["hex"])
    offset, segment = struct.unpack("<HH", vector)
    target = segment * 16 + offset
    assert 0xc0000 <= target < 0xf0000
    point = debug.breakpoint(target)["breakpoint_id"]
    armed = _points(debug)
    script = {"format": "fdisbull-script-1", "backend": "qemu-dos",
              "steps": [{"op": "step", "mode": "over"}, {"op": "step", "mode": "into"}]}
    saved = debug.project.debug_save_script("bios-stop.json", script)
    report = debug.script(script_id=saved["script_id"], timeout_ms=10000)
    over, suffix = _script_results(report, saved, True)
    assert suffix is None and not over["step_over_completed"]
    assert over["kind"] == "interrupt" and over["outcome"] == "breakpoint"
    assert over["native_result"]["breakpoints"] == [point]
    assert over["control"]["released"] and _points(debug) == armed
    stopped = debug.registers()
    assert _word(stopped, "cs") == segment and _ip(stopped) == offset
    assert _word(stopped, "ss") == _word(entry, "ss")
    assert _word(stopped, "sp", "esp", "rsp") == _word(entry, "sp", "esp", "rsp") - 6
    frame = debug.memory(over["before"]["return_slot"]["address"], space="physical", length=6)
    assert frame["hex"] == over["before"]["return_slot"]["expected_hex"]
    # A separate explicit resume must run past both former return sites.
    debug.delete_breakpoint(point)
    return _exit_code(debug.run(timeout_ms=10000), qemu=True)


def _video_steps(debug, qemu, route):
    entry = debug.registers()
    base = 16 * (_word(entry, "cs") if qemu else debug.status()["mapping"]["static_load_segment"])
    initial = _points(debug)
    if qemu:
        assert debug.capabilities['video_interrupt_step_over'] == 'real16-dos-video-int10-v1'

    def stored():
        return bytes.fromhex(debug.memory(base + 0x130, length=2)["hex"])

    assert _position(entry, entry) == (0x100, 0) and stored() == b"\xff\xff"
    for ax, ip in ((0x13, 0x105), (0x0F00, 0x10A)):
        debug.step()
        before = debug.registers()
        assert _position(before, entry) == (ip - 2, 0)
        assert _word(before, "eax", "rax") == ax
        if route == "python" and ax == 0x13:
            conflict = debug.breakpoint(base + ip)["breakpoint_id"]
            controls = _points(debug)
            with pytest.raises(ValueError, match="return point conflicts"):
                debug.step(mode="over", timeout_ms=5000)
            assert _position(debug.registers(), entry) == (ip - 2, 0)
            assert _points(debug) == controls and stored() == b"\xff\xff"
            debug.delete_breakpoint(conflict)
        if route == "saved":
            script = {"format": "fdisbull-script-1", "steps": [{"op": "step", "mode": "over"}]}
            if qemu:
                script["backend"] = "qemu-dos"
            saved = debug.project.debug_save_script(f"video-{ip}.json", script)
            report = debug.script(script_id=saved["script_id"], timeout_ms=10000)
            assert report["ok"] and report["completed_steps"] == 1
            assert report["script_sha256"] == saved["sha256"]
            result = report["steps"][0]["result"]
        elif route == "client":
            reply = debug.call("execution.step", {"mode": "over"})
            assert reply["outcome"] == "breakpoint" and reply["step_over_completed"] is True
            assert _position(reply["registers"], entry) == (ip, 0)
            result = reply["native_result"]
        else:
            result = debug.step(mode="over", timeout_ms=5000)
        if qemu:
            assert result["model"] == "real16-dos-video-int10-v1"
            assert result["kind"] == "interrupt" and result["step_over_completed"] is True
            assert result["instruction_completed"] is None
            assert result["control"]["released"] and result["outcome"] == "breakpoint"
            assert result["before"]["interrupt"]["ax"] == ax
            assert result["native_result"]["breakpoints"] == [result["control"]["breakpoint_id"]]
        else:
            assert result["interrupt"] == {"vector": 0x10, "ax": ax}
            assert result["completed"] and result["return_point"]["released_by"] == "breakpoints.delete"
        assert _position(debug.registers(), entry) == (ip, 0)
        assert stored() == b"\xff\xff" and _points(debug) == initial
    mode = _word(debug.registers(), "eax", "rax") & 0xff
    assert mode == 0x13
    debug.step()
    assert _position(debug.registers(), entry) == (0x10D, 0)
    assert stored()[0] == mode and _points(debug) == initial
    stopped = debug.run(timeout_ms=10000, **({} if qemu else {"fast_forward": True}))
    assert _exit_code(stopped, qemu=qemu) == 37
    return mode


@pytest.mark.parametrize("route", ["python", "saved", "mz"])
def test_paired_public_video_step_over(tmp_path, parity_inputs, route):
    legacy = _video_case(tmp_path / "dosbox", parity_inputs, False, route)
    assert _video_case(tmp_path / "qemu", parity_inputs, True, route) == legacy


# Original COM. Each poll starts with ZF opposite to the required result.
# The guest waits three BIOS ticks for a real press and release, records
# the peeked word and the later blocking read, then checks for a duplicate.
KEYBOARD = bytes.fromhex(
    "b80101 08c0 cd16 7557"                   # 0105 status, nonempty -> fail
    "30e4 cd1a 89d3 30e4 cd1a 29da 83fa03 72f5"
    "31c0 b401 cd16 743e a37001"              # 011E status, empty -> fail
    "31c0 cd16 a37201"                        # 0127 read the same BIOS word
    "b80101 08c0 cd16 752b b8254c cd21"       # 0131 status, nonempty -> fail
).ljust(0x60, b"\x90") + bytes.fromhex("b8014c cd21").ljust(0x10, b"\x90") + b"\xff" * 4


def _keyboard_case(directory, runtime, qemu, exercise, *, checkpoint_tool=None, image=KEYBOARD):
    game = directory / "game"
    game.mkdir(parents=True)
    program = game / "KEYS.COM"
    program.write_bytes(image)
    database = directory / "keys.fdb"
    options = (dict(_qemu_launch_options(runtime), qemu_clock="virtual")
               if qemu else {"backend": "dosbox"})
    if checkpoint_tool is not None:
        options["qemu_checkpoint_tool"] = checkpoint_tool
    owner = None
    try:
        with Project.create(database, program, image="com") as project:
            project.analyze(max_instructions=64)
            executable = runtime["qemu" if qemu else "dosbox"]
            with project.debugger(str(executable), game, **options) as debug:
                owner = _owned_process(debug, qemu=qemu)
                entry = debug.registers()
                base = 16 * (_word(entry, "cs") if qemu else debug.status()["mapping"]["static_load_segment"])

                def reach(ip):
                    point = debug.breakpoint(base + ip)["breakpoint_id"]
                    stop = debug.run(timeout_ms=15000)
                    assert stop["outcome"] == "breakpoint" and _ip(debug.registers()) == ip
                    debug.delete_breakpoint(point)
                    assert _position(debug.registers(), entry) == (ip, 0)

                result = exercise(debug, entry, base, reach, qemu)
                assert _owned_process(debug, qemu=qemu) is owner
                return result
    finally:
        if owner is not None:
            assert owner.poll() == 0
        assert program.read_bytes() == image
        assert digest(runtime["boot_image"]) == runtime["boot_sha256"]
        assert digest(runtime["boot"]["image"]) == runtime["boot"]["prepared_sha256"]


def _keyboard_polls(debug, entry, base, reach, qemu):
    """Stop before each conditional jump. Compare the single intervening BIOS read."""
    initial = _points(debug)
    if qemu:
        assert debug.capabilities['keyboard_interrupt_step_over'] == 'real16-dos-int16-status-v1'

    def words():
        return struct.unpack("<HH", bytes.fromhex(debug.memory(base + 0x170, length=4)["hex"]))

    def poll(ip, *, empty, route):
        reach(ip)
        before = debug.registers()
        assert bool(_word(before, "flags", "eflags", "rflags") & 0x40) is not empty
        if ip == 0x11e:
            if qemu:
                assert debug.input_schedule_observe()["state"] == "dispatched"
                assert not debug._input_schedule_bound() and not debug.input_state()["pending_edges"]
                assert not debug.input_state()["leases"]
            else:
                keys = debug.keyboard_state()["keyboard"]
                assert keys["pending_events"] == keys["owned_keys"] == 0
        if route == "script":
            script = {"format": "fdisbull-script-1", "steps": [{"op": "step", "mode": "over"}]}
            if qemu:
                script["backend"] = "qemu-dos"
            saved = debug.project.debug_save_script("last-poll.json", script)
            report = debug.script(script_id=saved["script_id"], timeout_ms=10000)
            assert report["ok"] and report["completed_steps"] == 1
            assert report["script_sha256"] == saved["sha256"]
            result = report["steps"][0]["result"]
        elif route == "client" and qemu:
            reply = debug.call("execution.step", {"mode": "over"})
            assert reply["step_over_completed"] and reply["outcome"] == "breakpoint"
            assert reply["register_projection"] == "real16"
            assert _position(reply["registers"], entry) == (ip + 2, 0)
            assert int(reply["registers"]["general"]["eax"], 16) & 0xffff == 0x256b
            result = reply["native_result"]
        else:
            result = debug.step(mode="over", timeout_ms=5000)
        after = debug.registers()
        assert _position(after, entry) == (ip + 2, 0) and _points(debug) == initial
        assert bool(_word(after, "flags", "eflags", "rflags") & 0x40) is empty
        if not empty:
            assert _word(after, "ax", "eax", "rax") == 0x256b
        if qemu:
            assert result["model"] == "real16-dos-int16-status-v1"
            assert result["step_over_completed"] is True and result["instruction_completed"] is None
            assert result["control"]["released"] and result["outcome"] == "breakpoint"
            assert result["native_result"]["breakpoints"] == [result["control"]["breakpoint_id"]]
            queue = result["before"]["interrupt"]["keyboard"]
            assert queue["front_word"] == (None if empty else 0x256b)
            assert result["after"]["keyboard"] == dict(queue, zero_flag=empty)
        else:
            assert result["interrupt"] == {"vector": 0x16, "ax": _word(before, "eax", "rax")}
            assert result["completed"] and result["return_point"]["released_by"] == "breakpoints.delete"

    poll(0x105, empty=True, route="python")
    assert debug.keyboard_press("k", hold_ms=40, gap_ms=40)
    poll(0x11e, empty=False, route="client")
    assert words() == (0xffff, 0xffff)
    reach(0x127)
    assert words() == (0x256b, 0xffff)
    if qemu:
        assert debug.capabilities["keyboard_read_step_over"] == "real16-dos-int16-read-v1"
        before = _word(debug.registers(), "flags", "eflags", "rflags")
        assert before & 0x40
        result = debug.step(mode="over", timeout_ms=5000)
        assert result["model"] == "real16-dos-int16-read-v1" and result["step_over_completed"]
        assert result["outcome"] == "breakpoint" and result["control"]["released"]
        assert result["native_result"]["breakpoints"] == [result["control"]["breakpoint_id"]]
        queue = result["before"]["interrupt"]["keyboard"]
        assert queue["front_word"] == 0x256b and queue["head"] != queue["tail"]
        assert result["after"]["keyboard"] == dict(head=queue["tail"], tail=queue["tail"],
            front_word=None, legacy_ax=None, consumed_word=0x256b, returned_ax=0x256b)
        assert _word(debug.registers(), "flags", "eflags", "rflags") == before
    else:
        # The legacy wrapper refuses reads. Observe the same two sites explicitly.
        with pytest.raises(ValueError, match="AH=01h|ordinary mapped"):
            debug.step(mode="over", timeout_ms=5000)
        assert _points(debug) == initial and _ip(debug.registers()) == 0x127
        reach(0x129)
    assert _points(debug) == initial and _position(debug.registers(), entry) == (0x129, 0)
    assert _word(debug.registers(), "ax", "eax", "rax") == 0x256b
    assert words() == (0x256b, 0xffff)
    poll(0x131, empty=True, route="script")
    stored = words()
    assert stored == (0x256b, 0x256b)
    exited = _exit_code(debug.run(timeout_ms=10000), qemu=qemu)
    assert exited == 37
    return stored, exited


def test_paired_keyboard_poll_preserves_one_key(tmp_path, parity_inputs):
    legacy = _keyboard_case(tmp_path / "dosbox", parity_inputs, False, _keyboard_polls)
    assert _keyboard_case(tmp_path / "qemu", parity_inputs, True, _keyboard_polls) == legacy


def _typed_bios_image():
    # Give all three physical press/release pairs eight BIOS ticks to settle.
    # Each key is peeked then consumed. The guest stores all six observations.
    image = bytes.fromhex("30e4 cd1a 89d3 30e4 cd1a 29da 83fa08 72f5")
    offsets = []
    for index in range(6):
        image += bytes.fromhex("b401" if index % 2 == 0 else "31c0")
        offsets.append(0x100 + len(image))
        image += bytes.fromhex("cd16 a3") + (0x180 + 2*index).to_bytes(2, "little")
    empty = 0x102 + len(image)
    image += bytes.fromhex("b401 cd16 b8254c cd21")
    image = image.ljust(0x80, b"\x90") + b"\xff" * 12
    return image, offsets, empty


def _typed_bios_queue(path, runtime, qemu):
    image, offsets, empty = _typed_bios_image()

    def check(debug, entry, base, reach, qemu):
        initial = _points(debug)
        expected = [0x256b, 0x266c, 0x256b]
        assert debug.keyboard_type("klk", hold_ms=40, gap_ms=40)
        for i, ip in enumerate(offsets):
            reach(ip)
            if not i:
                if qemu:
                    assert debug.input_schedule_observe()["state"] == "dispatched"
                    assert not debug._input_schedule_bound() and not debug.input_state()["pending_edges"]
                    assert not debug.input_state()["leases"]
                else:
                    keys = debug.keyboard_state()["keyboard"]
                    assert keys["pending_events"] == keys["owned_keys"] == 0
            if qemu:
                if i % 2:
                    row = debug.call("execution.step", {"mode": "over"})
                    assert row["step_over_completed"]
                    result = row["native_result"]
                    before = result["before"]["interrupt"]["keyboard"]
                    after = result["after"]["keyboard"]
                    pending = expected[i // 2:]
                    assert [before["front_word"], *before.get("remaining_words", [])] == pending
                    assert after["consumed_word"] == after["returned_ax"] == pending[0]
                    assert after["front_word"] == (pending[1] if len(pending) > 1 else None)
                    assert after.get("remaining_words", []) == pending[2:]
                else:
                    result = debug.step(mode="over")
                    assert result["step_over_completed"] and not result["after"]["keyboard"]["zero_flag"]
                assert result["control"]["released"]
            elif i % 2:
                with pytest.raises(ValueError, match="ordinary mapped"):
                    debug.step(mode="over")
                assert _ip(debug.registers()) == ip
                reach(ip + 2)
            else:
                assert debug.step(mode="over")["completed"]
            regs = debug.registers()
            assert _position(regs, entry) == (ip+2, 0) and _points(debug) == initial
            assert _word(regs, "ax", "eax", "rax") == expected[i // 2]
        reach(empty)
        last = debug.step(mode="over")
        assert last["step_over_completed" if qemu else "completed"]
        assert _word(debug.registers(), "flags", "eflags", "rflags") & 0x40
        words = struct.unpack("<6H", bytes.fromhex(debug.memory(base+0x180, length=12)["hex"]))
        assert words == tuple(word for word in expected for _ in range(2))
        assert _exit_code(debug.run(timeout_ms=10000), qemu=qemu) == 37
        return words

    return _keyboard_case(path, runtime, qemu, check, image=image)


def test_paired_queued_bios_reads_preserve_order(tmp_path, parity_inputs, record_property):
    legacy = _typed_bios_queue(tmp_path / "dosbox", parity_inputs, False)
    assert _typed_bios_queue(tmp_path / "qemu", parity_inputs, True) == legacy
    record_property("peek_and_read", ",".join(f"{value:04x}" for value in legacy))
    record_property("guest_exit", 37)
