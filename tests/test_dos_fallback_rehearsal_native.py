"""Opt-in DOSBox fallback rehearsal across the two native state formats.

A QEMU DOS process checkpoint and a DOSBox-X native state are different
serializers. The migration policy forbids loading either as the other, and a
backend failure must never silently launch the retained fallback. This bounded
rehearsal captures one state per backend on the same authored COM project,
cross-loads each into the other backend, and then explicitly completes the
program in DOSBox-X after the QEMU refusal.

It is a rehearsal of state separation and explicit fallback selection, not the
full campaign: no real-game compatibility, no recovery of an interrupted
QEMU session, and no removal review.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import digest, prepare_dos_baseline


# 0100: mov ah,01 / int 16h / jz 0100
# 0106: mov ah,00 / int 16h / store AL and marker at 0140
# 0112: wait for two BIOS ticks after storing the input, then exit 37
_COM = bytes.fromhex(
    "b401cd1674fab400cd16a24001c6064101a5"
    "b400cd1a89164201b400cd1a2b16420183fa0272f3b8254ccd21"
).ljust(0x42, b"\0")
_POLL_RETURN_IP = 0x104
_EXIT_IP = 0x12A
_KEY_OFFSET = 0x40
_MARKER = 0xA5
_REQUIRE_REHEARSAL = "FDISBULL_REQUIRE_DOSBOX_FALLBACK_REHEARSAL"


def _runtime():
    if os.environ.get(_REQUIRE_REHEARSAL) != "1":
        pytest.skip("Set FDISBULL_REQUIRE_DOSBOX_FALLBACK_REHEARSAL=1 for the fallback rehearsal")
    if os.environ.get("FDISBULL_REQUIRE_QEMU_DOS_OS") != "1":
        pytest.fail("The rehearsal requires the explicitly admitted QEMU DOS runtime environment")
    names = {
        "dosbox": "FDISBULL_DOSBOX",
        "qemu": "FDISBULL_QEMU_DOS",
        "boot_image": "FDISBULL_QEMU_DOS_BOOT_IMAGE",
        "mcopy": "FDISBULL_QEMU_DOS_MCOPY",
        "firmware": "FDISBULL_QEMU_DOS_FIRMWARE",
        "qemu_img": "FDISBULL_QEMU_IMG",
    }
    values = {name: os.environ.get(variable) for name, variable in names.items()}
    missing = [names[name] for name, value in values.items() if not value]
    if missing:
        pytest.fail("Missing fallback rehearsal inputs: " + ", ".join(missing))
    result = {name: Path(value).expanduser().resolve(strict=True)
              for name, value in values.items() if name != "mcopy"}
    result["mcopy"] = Path(values["mcopy"]).expanduser().absolute()
    for name in ("dosbox", "qemu", "mcopy", "qemu_img"):
        path = result[name]
        if not path.is_file() or not os.access(path, os.X_OK):
            pytest.fail(f"{name} must name an executable file: {path}")
    if not result["boot_image"].is_file():
        pytest.fail(f"boot_image must name a file: {result['boot_image']}")
    if not result["firmware"].is_dir():
        pytest.fail(f"firmware must name a directory: {result['firmware']}")
    return result


def _number(value):
    return int(value, 0) if isinstance(value, str) else value


def _ip(registers):
    value = registers.get("instruction_pointer", registers.get("ip"))
    assert value is not None, registers
    return int(value, 16) if isinstance(value, str) and not value.lower().startswith("0x") else _number(value)


def _register_word(registers, *names):
    value = None
    for name in names:
        for values in (registers.get("general", {}), registers.get("registers", {}), registers):
            if name in values:
                value = values[name]
                break
        if value is not None:
            break
    assert value is not None, registers
    return int(value, 16) if isinstance(value, str) and not value.lower().startswith("0x") else _number(value)


def _open(project, runtime, game, disk, backend):
    if backend == "dosbox":
        return project.debugger(str(runtime["dosbox"]), game, backend="dosbox")
    if backend != "qemu-dos":
        raise ValueError("Fallback rehearsal requires an explicit dosbox or qemu-dos backend")
    return project.debugger(
        str(runtime["qemu"]), game, backend="qemu-dos",
        dos_boot_image=str(disk), dos_mcopy=str(runtime["mcopy"]),
        dos_startup_batch="FDAUTO.BAT",
        qemu_transport="pipe", qemu_firmware=str(runtime["firmware"]),
        qemu_clock="virtual", qemu_checkpoint_tool=str(runtime["qemu_img"]),
        boot_timeout_ms=30000,
    )


def _idle_keyboard(debug, backend):
    if backend == "dosbox":
        state = debug.keyboard_state()["keyboard"]
        assert state["pending_events"] == 0 and state["owned_keys"] == 0, state
        return state
    state = debug.input_state()
    assert state["pending_edges"] == 0 and state["leases"] == {}, state
    assert not debug._input_schedule_bound()
    return state


def _break_at(debug, backend, address):
    source_offset = address - 0x100
    if backend == "dosbox":
        return debug.breakpoint(debug.static_base + source_offset)
    process = debug.dos_process_info()
    base = _number(process["source_mapping"]["runtime_base"])
    return debug.breakpoint(base + source_offset)


def _reach_landmark(debug, backend):
    assert debug.registers().get("cpu_mode") == "real"
    poll = _break_at(debug, backend, _POLL_RETURN_IP)
    stopped = debug.run(timeout_ms=15000)
    assert stopped["outcome"] == "breakpoint", stopped
    registers = debug.registers()
    assert _ip(registers) == _POLL_RETURN_IP
    flags = _register_word(registers, "flags", "eflags", "rflags")
    assert flags & 0x40, registers  # BIOS INT 16h/AH=01h reported ZF=1.
    _idle_keyboard(debug, backend)
    # The landmark stop must not pre-empt the later key-dispatch run.
    debug.delete_breakpoint(poll["breakpoint_id"])


def _save_at_landmark(debug, backend, name):
    for attempt in range(5):
        try:
            return debug.save_state(name)
        except Exception as exc:
            if (backend != "dosbox" or "VGA mode change is pending" not in str(exc)
                    or attempt == 4):
                raise
            debug.run(guest_ms=20, timeout_ms=5000, fast_forward=True)
            poll = _break_at(debug, backend, _POLL_RETURN_IP)
            stopped = debug.run(timeout_ms=5000, fast_forward=True)
            assert stopped["outcome"] == "breakpoint", stopped
            assert _ip(debug.registers()) == _POLL_RETURN_IP
            debug.delete_breakpoint(poll["breakpoint_id"])
    raise AssertionError("unreachable")


def _complete_in_dosbox(debug):
    _idle_keyboard(debug, "dosbox")
    exit_breakpoint = _break_at(debug, "dosbox", _EXIT_IP)
    receipt = debug.keyboard_press("k", hold_ms=40, gap_ms=40)
    assert receipt
    stopped = debug.run(timeout_ms=15000)
    assert stopped["outcome"] == "breakpoint", stopped
    assert _ip(debug.registers()) == _EXIT_IP
    address = debug.static_base + _KEY_OFFSET
    memory = debug.memory(address, length=2)
    assert bytes.fromhex(memory["hex"]) == b"k" + bytes([_MARKER]), memory
    assert _register_word(debug.registers(), "ax", "eax", "rax") & 0xFFFF == 0x4C25
    debug.delete_breakpoint(exit_breakpoint["breakpoint_id"])
    exited = debug.run(timeout_ms=5000)
    assert exited["outcome"] == "guest_exit", dict(stop=exited, registers=debug.registers())
    return exited["session"]["stop_reason"]["guest_exit"]["requested_exit_code"]


def test_native_states_do_not_cross_backends_and_dosbox_fallback_completes(tmp_path, monkeypatch):
    runtime = _runtime()
    boot_hash = digest(runtime["boot_image"])
    baseline = prepare_dos_baseline(runtime["boot_image"], tmp_path / "baseline.img", runtime["mcopy"])
    disk = baseline["image"]
    game = tmp_path / "game"
    game.mkdir()
    source = game / "CHECK.COM"
    source.write_bytes(_COM)
    with Project.create(tmp_path / "rehearsal.fdb", source, image="com") as project:
        project.analyze(max_instructions=64)
        observed = {}

        with _open(project, runtime, game, disk, "dosbox") as dosbox:
            _reach_landmark(dosbox, "dosbox")
            saved_dosbox = _save_at_landmark(dosbox, "dosbox", "dosbox-before-input.sav")
        assert saved_dosbox["metadata"]["format"] == "dosbox-x-native"
        observed["dosbox_state"] = dict(format=saved_dosbox["metadata"]["format"],
                                        sha256=saved_dosbox["sha256"])

        with _open(project, runtime, game, disk, "qemu-dos") as qemu:
            _reach_landmark(qemu, "qemu-dos")
            saved_qemu = _save_at_landmark(qemu, "qemu-dos", "qemu-before-input.qcow2")
        observed["qemu_state"] = dict(format=saved_qemu["metadata"]["format"],
                                      sha256=saved_qemu["sha256"])
        assert saved_qemu["metadata"]["format"] == "fdisbull-qemu-dos-process-qcow2-v2"
        assert saved_qemu["metadata"]["format"] != saved_dosbox["metadata"]["format"]

        # A live QEMU owner refuses the DOSBox state before any restore attempt
        # and stays the selected backend; no fallback process is launched.
        with _open(project, runtime, game, disk, "qemu-dos") as qemu:
            owner_pid = qemu.vm.process.pid
            with pytest.raises(ValueError, match="DOSBox native state cannot be loaded as a QEMU DOS process checkpoint"):
                qemu.load_state(saved_dosbox["artifact"])
            assert qemu.vm.process.poll() is None
            assert qemu.vm.process.pid == owner_pid
            assert qemu.registers().get("cpu_mode") == "real"

            # The breakpoint cancels the armed input before dispatch.
            _reach_landmark(qemu, "qemu-dos")
            lease = qemu.keyboard_key_down("a")["lease"]
            armed = qemu.input_schedule(1_000_000_000)
            assert armed["state"] == "armed", armed
            early = _break_at(qemu, "qemu-dos", _POLL_RETURN_IP)
            stopped = qemu.run(timeout_ms=5000)
            assert stopped["outcome"] == "breakpoint", stopped
            delivery = stopped["input_delivery"]
            assert delivery["state"] == "cancelled" and delivery["requires_resolution"] is True, delivery
            assert delivery["dispatch_ns"] is None
            assert qemu.vm.process.poll() is None and qemu.vm.process.pid == owner_pid
            with pytest.raises(ValueError, match="reschedule or cancel"):
                qemu.run(timeout_ms=1000)
            assert qemu.vm.process.poll() is None and qemu.vm.process.pid == owner_pid
            cancelled = qemu.input_cancel_pending()
            assert cancelled["cancelled_edges"] >= 1, cancelled
            if lease in cancelled["retained_dispatched_holds"]:
                qemu.keyboard_key_up(lease)
            assert qemu.input_state()["pending_edges"] == 0
            assert qemu.input_schedule_observe()["requires_resolution"] is False
            qemu.delete_breakpoint(early["breakpoint_id"])
            observed["cancelled_before_dispatch"] = dict(
                state=delivery["state"], dispatch_ns=delivery["dispatch_ns"],
                requires_resolution=delivery["requires_resolution"],
                resolved_edges=cancelled["cancelled_edges"])
            observed["qemu_refusal"] = dict(owner_stayed=qemu.vm.process.pid == owner_pid)

            # Exercise the separate case where the owner actually loses the
            # acknowledgement. Forward one real command, then discard its reply.
            sent = []
            call = qemu.vm.qmp.call

            def lose_input_reply(command, *args, **kwargs):
                result = call(command, *args, **kwargs)
                if command == "input-send-event":
                    sent.append(command)
                    raise TimeoutError("discarded native input acknowledgement")
                return result

            started_runs = project.db.execute("SELECT count(*) FROM debug_runs").fetchone()[0]
            qemu.keyboard_key_down("b")
            with monkeypatch.context() as patch:
                patch.setattr(qemu.vm.qmp, "call", lose_input_reply)
                with pytest.raises(TimeoutError, match="discarded native input acknowledgement"):
                    qemu.run(timeout_ms=5000)
            state = qemu.input_state()
            assert state["last_delivery"]["delivery"] == "delivery_unknown", state
            assert not state["valid"] and not state["leases"] and state["pending_edges"] == 0
            assert qemu.vm.process.poll() is not None
            assert sent == ["input-send-event"]
            assert project.db.execute("SELECT count(*) FROM debug_runs").fetchone()[0] == started_runs
            observed["lost_acknowledgement"] = dict(
                delivery=state["last_delivery"]["delivery"], sends=len(sent),
                owner_returncode=qemu.vm.process.returncode)

        # The retained fallback is selected explicitly. It refuses the QEMU
        # state, then runs the same authored source to its guest exit code.
        with _open(project, runtime, game, disk, "dosbox") as dosbox:
            with pytest.raises(ValueError, match="QEMU native state cannot be loaded into DOSBox"):
                dosbox.load_state(saved_qemu["artifact"])
            assert dosbox.registers().get("cpu_mode") == "real"
            _reach_landmark(dosbox, "dosbox")
            exit_code = _complete_in_dosbox(dosbox)
        observed["dosbox_fallback"] = dict(exit_code=exit_code)
        assert exit_code == 37

    assert digest(runtime["boot_image"]) == boot_hash
    assert source.read_bytes() == _COM
    assert hashlib.sha256(source.read_bytes()).hexdigest() == hashlib.sha256(_COM).hexdigest()
    observed["source_sha256"] = hashlib.sha256(_COM).hexdigest()
    print(json.dumps(observed, sort_keys=True))
