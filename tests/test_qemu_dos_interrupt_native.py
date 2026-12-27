"""Standalone DOS BIOS step-over with no reference executable."""
import os

import pytest

from support.dos_process_fixture import BASELINE_CONFIG, digest, prepare_dos_baseline
from fdisbull.project import Project
from test_paired_public_call_native import KEYBOARD, _keyboard_case, _points, _script_results, _video_case
from test_qemu_dosbox_parity_native import _exit_code, _ip, _qemu_launch_options, _word
from test_qemu_dos_workloads_native import _workload_inputs


@pytest.fixture
def video_runtime(tmp_path, request):
    if os.environ.get("FDISBULL_REQUIRE_QEMU_DOS_INTERRUPTS") != "1":
        pytest.skip("Select the independent DOS interrupt checks")
    assert os.environ.get("FDISBULL_REQUIRE_QEMU_DOS_OS") == "1"
    assert request.config.option.maxfail == 1 and not getattr(request.config.option, "numprocesses", None)
    runtime = _workload_inputs(paired=False)
    assert "dosbox" not in runtime
    runtime["boot"] = prepare_dos_baseline(
        runtime["boot_image"], tmp_path / "dos-baseline.img", runtime["mcopy"],
        config=b"SWITCHES=/F\r\n" + BASELINE_CONFIG)
    assert digest(runtime["boot_image"]) == runtime["boot_sha256"]
    return runtime


@pytest.mark.parametrize("route", ["operator", "client", "mz"])
def test_video_interrupt_returns_or_preserves_first_stop(tmp_path, video_runtime, route, record_property):
    result = _video_case(tmp_path / "qemu", video_runtime, True, route)
    assert result == (37 if route == "operator" else 0x13)
    record_property("route", route)
    record_property("boot_sha256", video_runtime["boot_sha256"])
    record_property("emulator_sha256", digest(video_runtime["qemu"]))


def test_queued_bios_reads_preserve_order(tmp_path, video_runtime, record_property):
    from test_paired_public_call_native import _typed_bios_queue
    observed = _typed_bios_queue(tmp_path / "qemu", video_runtime, True)
    record_property("peek_and_read", ",".join(f"{value:04x}" for value in observed))
    record_property("guest_exit", 37)


def test_reopen_after_first_of_three_buffered_keys(tmp_path, video_runtime, record_property):
    from test_paired_public_call_native import _typed_bios_image
    image, offsets, empty = _typed_bios_image()
    tool = os.environ["FDISBULL_QEMU_IMG"]
    directory = tmp_path / "queued"

    def save_after_read(debug, entry, base, reach, qemu):
        assert debug.keyboard_type("klk", hold_ms=40, gap_ms=40)
        reach(offsets[1])
        assert debug.input_schedule_observe()["state"] == "dispatched" and not debug._input_schedule_bound()
        assert not debug.input_state()["pending_edges"] and not debug.input_state()["leases"]
        first = debug.call("execution.step", {"mode": "over"})
        assert first["step_over_completed"] and _ip(debug.registers()) == offsets[1]+2
        queue = first["native_result"]["after"]["keyboard"]
        assert queue["consumed_word"] == queue["returned_ax"] == 0x256b
        assert queue["front_word"] == 0x266c and queue["remaining_words"] == [0x256b]
        assert debug.memory(base+0x180, length=12)["hex"] == "6b25" + "ff" * 10
        return debug.save_state()["artifact"], debug.run_id, debug.dos_process_info()["capture_epoch"], base

    artifact, origin, prior, base = _keyboard_case(
        directory, video_runtime, True, save_after_read, checkpoint_tool=tool, image=image)
    options = dict(_qemu_launch_options(video_runtime), qemu_clock="virtual", qemu_checkpoint_tool=tool)
    with Project(directory / "keys.fdb") as project:
        with project.debugger(str(video_runtime["qemu"]), directory / "game", **options) as debug:
            initial = debug.vm.process
            epoch = debug.dos_process_info()["capture_epoch"]
            restored = debug.load_state(artifact)
            owner = debug.vm.process
            assert restored["source_binding_restored"] and restored["origin_run"] == origin != debug.run_id
            assert restored["capture_epoch"] not in (prior, epoch) and initial.poll() == 0 and initial is not owner
            assert not debug._input_schedule_bound() and not debug.input_state()["pending_edges"]
            assert not debug.input_state()["leases"] and _ip(debug.registers()) == offsets[1]+2
            assert _word(debug.registers(), "ax", "eax", "rax") == 0x256b
            assert debug.memory(base+0x180, length=12)["hex"] == "6b25" + "ff" * 10

            def arrive(ip):
                point = debug.breakpoint(base+ip)["breakpoint_id"]
                assert debug.run(timeout_ms=10000)["breakpoints"] == [point]
                debug.delete_breakpoint(point)
                assert _ip(debug.registers()) == ip

            arrive(offsets[3])
            doc = {"format": "fdisbull-script-1", "backend": "qemu-dos",
                   "steps": [{"op": "step", "mode": "over"}]}
            saved = project.debug_save_script("read-next.json", doc)
            report = debug.script(script_id=saved["script_id"], timeout_ms=10000)
            assert report["ok"] and report["script_sha256"] == saved["sha256"] and report["completed_steps"] == 1
            second = report["steps"][0]["result"]
            assert second["step_over_completed"]
            assert second["before"]["interrupt"]["keyboard"]["remaining_words"] == [0x256b]
            assert second["after"]["keyboard"]["consumed_word"] == 0x266c
            assert second["after"]["keyboard"]["front_word"] == 0x256b
            arrive(offsets[5])
            third = debug.step(mode="over")
            assert third["step_over_completed"] and third["after"]["keyboard"]["consumed_word"] == 0x256b
            assert third["after"]["keyboard"]["front_word"] is None
            arrive(empty)
            final = debug.step(mode="over")
            assert final["step_over_completed"] and final["after"]["keyboard"]["zero_flag"]
            assert debug.memory(base+0x180, length=12)["hex"] == "6b256b256c266c266b256b25"
            assert _exit_code(debug.run(timeout_ms=10000), qemu=True) == 37
        assert owner.poll() == 0
    assert (directory / "game" / "KEYS.COM").read_bytes() == image
    assert digest(video_runtime["boot_image"]) == video_runtime["boot_sha256"]
    assert digest(video_runtime["boot"]["image"]) == video_runtime["boot"]["prepared_sha256"]
    record_property("remaining_after_restore", "266c,256b")
    record_property("guest_exit", 37)


def _interrupt_keyboard(debug, entry, base, reach, qemu):
    assert qemu
    reach(0x105)
    vector = bytes.fromhex(debug.memory(0x58, space="physical", length=4)["hex"])
    assert vector == bytes.fromhex("2ee800f0")
    handler = debug.breakpoint(0xfe82e)["breakpoint_id"]
    armed = _points(debug)
    script = {"format": "fdisbull-script-1", "backend": "qemu-dos",
              "steps": [{"op": "step", "mode": "over"}, {"op": "step", "mode": "into"}]}
    saved = debug.project.debug_save_script("keyboard-stop.json", script)
    report = debug.script(script_id=saved["script_id"], timeout_ms=10000)
    result, suffix = _script_results(report, saved, True)
    assert suffix is None and result["outcome"] == "breakpoint" and not result["step_over_completed"]
    assert result["native_result"]["breakpoints"] == [handler]
    assert result["control"]["released"] and _points(debug) == armed
    regs = debug.registers()
    assert _word(regs, "cs") == 0xf000 and _ip(regs) == 0xe82e
    assert _word(regs, "ss") == _word(entry, "ss")
    assert _word(regs, "sp", "esp", "rsp") == _word(entry, "sp", "esp", "rsp") - 6
    slot = result["before"]["return_slot"]
    assert debug.memory(slot["address"], space="physical", length=6)["hex"] == slot["expected_hex"]
    assert slot["expected_hex"] != slot["expected_return_hex"]
    debug.delete_breakpoint(handler)

    # Continue explicitly. Save a buffered BIOS word after both host edges
    # were dispatched, before the guest observes or consumes it.
    reach(0x109)
    assert debug.keyboard_press("k", hold_ms=40, gap_ms=40)
    reach(0x11e)
    assert debug.input_schedule_observe()["state"] == "dispatched"
    assert not debug._input_schedule_bound()
    assert not debug.input_state()["pending_edges"] and not debug.input_state()["leases"]
    epoch = debug.dos_process_info()["capture_epoch"]
    checkpoint = debug.save_state()
    reach(0x131)
    assert debug.memory(base + 0x170, length=4)["hex"] == "6b256b25"
    assert _exit_code(debug.run(timeout_ms=10000), qemu=True) == 37
    return checkpoint["artifact"], epoch, base


def test_keyboard_bios_stop_and_reopened_buffer(tmp_path, video_runtime, record_property):
    tool = os.environ.get("FDISBULL_QEMU_IMG")
    assert tool
    directory = tmp_path / "qemu"
    artifact, prior_epoch, base = _keyboard_case(
        directory, video_runtime, True, _interrupt_keyboard, checkpoint_tool=tool)
    options = dict(_qemu_launch_options(video_runtime), qemu_clock="virtual", qemu_checkpoint_tool=tool)
    game = directory / "game"
    with Project(directory / "keys.fdb") as project:
        with project.debugger(str(video_runtime["qemu"]), game, **options) as session:
            initial = session.vm.process
            entry_epoch = session.dos_process_info()["capture_epoch"]
            restored = session.load_state(artifact)
            owner = session.vm.process
            assert initial.poll() == 0 and owner is not initial
            assert restored["source_binding_restored"]
            assert restored["capture_epoch"] not in (prior_epoch, entry_epoch)
            assert _ip(session.registers()) == 0x11e
            assert not session._input_schedule_bound()
            assert not session.input_state()["pending_edges"] and not session.input_state()["leases"]
            # No new input on the recipient. The status query leaves K for
            # the program's own read, then its final poll must report empty.
            result = session.call("execution.step", {"mode": "over"})
            assert result["outcome"] == "breakpoint" and result["step_over_completed"] is True
            assert _ip(result["registers"]) == 0x120
            assert _word(result["registers"], "eax", "rax") == 0x256b
            assert not (_word(result["registers"], "flags", "eflags", "rflags") & 0x40)
            assert result["native_result"]["after"]["keyboard"]["front_word"] == 0x256b
            assert session.memory(base + 0x170, length=4)["hex"] == "ffffffff"
            point = session.breakpoint(base + 0x127)["breakpoint_id"]
            assert session.run(timeout_ms=10000)["breakpoints"] == [point]
            session.delete_breakpoint(point)
            assert session.memory(base + 0x170, length=4)["hex"] == "6b25ffff"
            script = {"format": "fdisbull-script-1", "backend": "qemu-dos",
                      "steps": [{"op": "step", "mode": "over"}]}
            saved = project.debug_save_script("consume.json", script)
            report = session.script(script_id=saved["script_id"], timeout_ms=10000)
            assert report["script_sha256"] == saved["sha256"] and report["ok"]
            assert report["completed_steps"] == 1
            read = report["steps"][0]["result"]
            assert read["step_over_completed"] and read["model"] == "real16-dos-int16-read-v1"
            assert read["after"]["keyboard"]["consumed_word"] == read["after"]["keyboard"]["returned_ax"] == 0x256b
            assert read["after"]["keyboard"]["front_word"] is None and _ip(session.registers()) == 0x129
            point = session.breakpoint(base + 0x131)["breakpoint_id"]
            assert session.run(timeout_ms=10000)["breakpoints"] == [point]
            session.delete_breakpoint(point)
            assert session.memory(base + 0x170, length=4)["hex"] == "6b256b25"
            assert _exit_code(session.run(timeout_ms=10000), qemu=True) == 37
        assert owner.poll() == 0
    assert (game / "KEYS.COM").read_bytes() == KEYBOARD
    assert digest(video_runtime["boot_image"]) == video_runtime["boot_sha256"]
    assert digest(video_runtime["boot"]["image"]) == video_runtime["boot"]["prepared_sha256"]
    record_property("boot_sha256", video_runtime["boot_sha256"])
    record_property("emulator_sha256", digest(video_runtime["qemu"]))
    record_property("checkpoint_tool_sha256", digest(tool))


@pytest.mark.parametrize("case", ["empty", "two", "wrap", "handler-stop", "two-handler-stop", "bad-tail"])
def test_keyboard_read_at_the_bios_ring_boundary(tmp_path, video_runtime, case):
    # Seed the final BIOS slot and its successor in an authored COM.
    # MOV AH and STC leave ZF clear, unlike the XOR AX in KEYS.COM.
    two = case in ("two", "two-handler-stop", "bad-tail")
    tail = 0x3c if case == "empty" else 0x20 if two else 0x1e
    setup = bytes.fromhex(
        "b84000 8ec0 26c7061a003c00 26c7061c00" + tail.to_bytes(2, "little").hex()
        + " 26c7063c00e048 26c7061e006b25 b85a00 08c0 f9")
    if case == "bad-tail":
        setup = setup.replace(bytes.fromhex("1e006b25"), bytes.fromhex("1e00e01c"))
    # Read Up, poll the remaining K, consume it, then check empty.
    more = " b401 cd16 30e4 cd16 b401 cd16" if two else ""
    image = setup + bytes.fromhex("cd16" + more + " b8254c cd21")
    ip = 0x100 + len(setup)

    def check(debug, entry, base, reach, qemu):
        reach(ip)
        initial = _points(debug)
        def cursors():
            return debug.memory(0x41a, space="physical", length=4)["hex"]
        before = cursors()
        regs = debug.registers()
        flags = _word(regs, "flags", "eflags", "rflags")
        assert flags & 0x41 == 1 and _word(regs, "ax", "eax", "rax") == 0x5a
        if case in ("empty", "bad-tail"):
            with pytest.raises(ValueError, match="INT 16h"):
                debug.step(mode="over", timeout_ms=5000)
            assert _points(debug) == initial and cursors() == before and _ip(debug.registers()) == ip
            return  # Close this guest. Never dispatch a potentially blocking read.

        assert before == ("3c002000" if two else "3c001e00")
        if case.endswith("handler-stop"):
            handler = debug.breakpoint(0xfe82e)["breakpoint_id"]
            armed = _points(debug)
        reply = debug.call("execution.step", {"mode": "over"})
        result = reply["native_result"]
        assert result["model"] == "real16-dos-int16-read-v1" and result["control"]["released"]
        assert reply["outcome"] == "breakpoint" and result["instruction_completed"] is None
        if case.endswith("handler-stop"):
            assert not reply["step_over_completed"] and reply["stop_reason"]["breakpoint_id"] == handler
            assert _points(debug) == armed and cursors() == before
            assert _word(debug.registers(), "cs") == 0xf000 and _ip(debug.registers()) == 0xe82e
            debug.delete_breakpoint(handler)
            reach(ip + 2)  # Explicit continuation of the original read.
        else:
            assert reply["step_over_completed"]
            if two:
                assert result["before"]["interrupt"]["keyboard"]["remaining_words"] == [0x256b]
            second = 0x256b if two else None
            assert result["after"]["keyboard"] == dict(head=0x1e, tail=tail, front_word=second,
                legacy_ax=second, consumed_word=0x48e0, returned_ax=0x4800)
        assert _points(debug) == initial and cursors() == ("1e002000" if two else "1e001e00")
        regs = debug.registers()
        assert _ip(regs) == ip + 2 and _word(regs, "ax", "eax", "rax") == 0x4800
        assert _word(regs, "flags", "eflags", "rflags") == flags
        if two:
            for offset, pending in ((4, "1e002000"), (8, "20002000"), (12, "20002000")):
                reach(ip + offset)
                stop = debug.step(mode="over")
                assert stop["step_over_completed"] and cursors() == pending
                assert _ip(debug.registers()) == ip + offset + 2
                if offset == 12:
                    assert stop["after"]["keyboard"]["zero_flag"]
                else:
                    assert _word(debug.registers(), "ax", "eax", "rax") == 0x256b
            assert _points(debug) == initial
        assert _exit_code(debug.run(timeout_ms=10000), qemu=True) == 37

    _keyboard_case(tmp_path / "qemu", video_runtime, True, check, image=image)


@pytest.mark.parametrize("operator_stop", [False, True])
def test_mapped_branch_script_stops_at_the_first_competing_point(tmp_path, video_runtime, operator_stop):
    # XOR AX,AX leaves ZF set. MOV CX,0 makes JCXZ take the branch. JNZ
    # must fall through while the same flags are live. Both wrong paths exit 1.
    image = bytes.fromhex("31c0 b90000 e302 eb17 0f851300 eb02 9090 b8254c cd21")
    image = image.ljust(0x20, b"\x90") + bytes.fromhex("b8014c cd21")

    def check(debug, entry, base, reach, qemu):
        assert debug.capabilities["near_transfer_step_over"] == "real16-dos-near-transfer-v1"
        reach(0x105)
        initial = _points(debug)
        if operator_stop:
            operator = debug.breakpoint(base + 0x109)["breakpoint_id"]
        armed = _points(debug)
        script = {"format": "fdisbull-script-1", "backend": "qemu-dos",
                  "steps": [{"op": "step", "mode": "over"}, {"op": "step", "mode": "over"}]}
        saved = debug.project.debug_save_script("branches.json", script)
        report = debug.script(script_id=saved["script_id"], timeout_ms=10000)
        first, second = _script_results(report, saved, operator_stop)
        assert first["kind"] == "transfer" and first["control"] is None and _points(debug) == armed
        assert first["before"]["transfer"]["operation"] == "jcxz"
        assert first["before"]["transfer"]["expected_taken"] is True
        assert first["before"]["transfer"]["expected_ip"] == 0x109
        if operator_stop:
            assert first["outcome"] == "breakpoint" and not first["step_over_completed"] and second is None
            assert first["native_result"]["breakpoints"] == [operator] and _ip(debug.registers()) == 0x109
            assert "transfer" in str(report["error"]).lower()
            debug.delete_breakpoint(operator)
            reply = debug.call("execution.step", {"mode": "over"})
            assert reply["step_over_completed"]
            second = reply["native_result"]
        else:
            assert first["step_over_completed"] and first["after"]["ip"] == 0x109
        assert second["step_over_completed"] and second["before"]["transfer"]["operation"] == "jcc"
        assert second["before"]["transfer"]["expected_taken"] is False
        assert second["after"]["ip"] == _ip(debug.registers()) == 0x10d
        jump = debug.step(mode="over")
        assert jump["step_over_completed"] and jump["after"]["ip"] == _ip(debug.registers()) == 0x111
        assert _points(debug) == initial
        assert _exit_code(debug.run(timeout_ms=10000), qemu=True) == 37

    _keyboard_case(tmp_path / "qemu", video_runtime, True, check, image=image)


# Seed one pending midnight in this disposable guest, read with CF set,
# store AL, then read again. The program never alters the tick counter.
_CLOCK = bytes.fromhex(
    "b84000 8ec0 26c606700001 b84500 f9 cd1a a23001 b400 f9 cd1a a23101 b8254c cd21"
).ljust(0x30, b"\x90") + b"\xff\xff"


@pytest.mark.parametrize("operator_stop", [False, True])
def test_clock_read_pending_midnight_and_first_stop(tmp_path, video_runtime, operator_stop, record_property):
    game = tmp_path / "game"
    game.mkdir()
    source = game / "CLOCK.COM"
    source.write_bytes(_CLOCK)
    with Project.create(tmp_path / "clock.fdb", source, image="com") as project:
        project.analyze(max_instructions=64)
        options = dict(_qemu_launch_options(video_runtime), qemu_clock="virtual")
        with project.debugger(str(video_runtime["qemu"]), game, **options) as debug:
            assert debug.capabilities["clock_interrupt_step_over"] == "real16-dos-int1a-ticks-v1"
            owner = debug.vm.process
            base = int(debug.registers()["linear_pc"], 16) - 0x100

            def read(addr, size):
                return bytes.fromhex(debug.memory(addr, length=size, space="physical")["hex"])

            def reach(ip):
                point = debug.breakpoint(base + ip)["breakpoint_id"]
                assert debug.run(timeout_ms=10000)["breakpoints"] == [point]
                debug.delete_breakpoint(point)
                assert _ip(debug.registers()) == ip

            reach(0x10f)
            first = read(0x46c, 5)
            assert first[4] == 1 and read(base + 0x130, 2) == b"\xff\xff"
            assert _word(debug.registers(), "flags", "eflags", "rflags") & 1
            if operator_stop:
                handler = debug.breakpoint(0xffe6e)["breakpoint_id"]
                armed = _points(debug)
                script = {"format": "fdisbull-script-1", "backend": "qemu-dos",
                          "steps": [{"op": "step", "mode": "over"}, {"op": "step", "mode": "into"}]}
                saved = project.debug_save_script("clock-stop.json", script)
                report = debug.script(script_id=saved["script_id"], timeout_ms=10000)
                result, suffix = _script_results(report, saved, True)
                assert suffix is None and not result["step_over_completed"]
                assert result["outcome"] == "breakpoint" and result["native_result"]["breakpoints"] == [handler]
                assert result["control"]["released"] and _points(debug) == armed
                assert (_word(debug.registers(), "cs"), _ip(debug.registers())) == (0xf000, 0xfe6e)
                slot = result["before"]["return_slot"]
                assert read(slot["address"], 6).hex() == slot["expected_hex"] != slot["expected_return_hex"]
                assert read(0x46c, 5) == first
                debug.delete_breakpoint(handler)
                reach(0x111)
            else:
                result = debug.step(mode="over", timeout_ms=5000)
                assert result["step_over_completed"] is True and result["instruction_completed"] is None
                assert result["control"]["released"] and result["control"]["owner"] == "clock-step-over"
                assert result["after"]["clock"]["returned_al"] == 1
                slot = result["before"]["return_slot"]
                assert read(slot["address"], 6).hex() == slot["expected_return_hex"] != slot["expected_hex"]
            regs = debug.registers()
            assert _ip(regs) == 0x111 and _word(regs, "eax", "rax") & 0xff == 1
            assert not _word(regs, "flags", "eflags", "rflags") & 1
            assert _word(regs, "ecx", "rcx") << 16 | _word(regs, "edx", "rdx") == int.from_bytes(first[:4], "little")
            assert read(0x46c, 5) == first[:4] + b"\x00"
            reach(0x117)
            assert read(base + 0x130, 2) == b"\x01\xff"
            second = debug.call("execution.step", {"mode": "over"})
            assert second["step_over_completed"] is True and second["outcome"] == "breakpoint"
            assert _ip(second["registers"]) == 0x119 and _word(second["registers"], "eax", "rax") & 0xff == 0
            assert second["native_result"]["after"]["clock"]["returned_al"] == 0
            reach(0x11c)
            assert read(base + 0x130, 2) == b"\x01\x00"
            assert _exit_code(debug.run(timeout_ms=10000), qemu=True) == 37
        assert owner.poll() == 0
    assert source.read_bytes() == _CLOCK
    assert digest(video_runtime["boot_image"]) == video_runtime["boot_sha256"]
    assert digest(video_runtime["boot"]["image"]) == video_runtime["boot"]["prepared_sha256"]
    record_property("boot_sha256", video_runtime["boot_sha256"])
    record_property("emulator_sha256", digest(video_runtime["qemu"]))
    record_property("midnight_reads", "1,0")
