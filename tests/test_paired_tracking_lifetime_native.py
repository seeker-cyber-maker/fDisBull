"""Opt-in tracking diagnostics on identical authored COM bytes.

DOSBox-X has an owned launch tracker. Ordinary qemu-dos reports no attached
tracker and exposes its own load verification and epoch via debug-dos-process.
A source map at entry does not establish a continuous execution history.
"""
from copy import deepcopy
import os

import pytest

from fdisbull.cli import public_addresses
from fdisbull.debugger import DebugWorkspace
from fdisbull.project import Project
from support.dos_process_fixture import BASELINE_CONFIG, digest, prepare_dos_baseline
from test_paired_tracking_lifetime import (
    FOREIGN_RUN, NEXT_IP, NO_TRACKER, PROGRAM, SAVED_IP, SOURCE_HASH,
    check_routes, diagnostics, dos_mapping, refused, retired, success,
)
from test_qemu_dosbox_parity_native import (
    _exit_code, _ip, _native_inputs, _owned_process, _qemu_launch_options, _word,
)


@pytest.fixture
def paired_tracking_inputs(request, tmp_path):
    if os.environ.get("FDISBULL_REQUIRE_PAIRED_TRACKING") != "1":
        pytest.skip("Select the paired tracking lifetime check explicitly")
    assert os.environ.get("FDISBULL_REQUIRE_QEMU_DOS_OS") == "1"
    assert request.config.getoption("--require-native")
    assert request.config.option.maxfail == 1
    assert not getattr(request.config.option, "numprocesses", None)
    runtime = _native_inputs()
    runtime["tool"] = os.environ["FDISBULL_QEMU_IMG"]
    assert os.path.isfile(runtime["tool"]) and os.access(runtime["tool"], os.X_OK)
    runtime["boot_sha256"] = digest(runtime["boot_image"])
    runtime["boot"] = prepare_dos_baseline(
        runtime["boot_image"], tmp_path / "tracking-baseline.img", runtime["mcopy"],
        config=b"SWITCHES=/F\r\n" + BASELINE_CONFIG)
    assert digest(runtime["boot_image"]) == runtime["boot_sha256"]
    return runtime


def process_view(workspace, debug):
    process = debug.dos_process_info()
    assert success(workspace, debug.project.path, "debug-dos-process",
                   run=debug.run_id, context="machine") == public_addresses(process)
    expected = deepcopy(process)
    process["source_mapping"].clear()
    assert debug.dos_process_info() == expected
    return expected


def observe_stop(workspace, debug, qemu, psp, ip):
    """A diagnostic read must leave the CPU and its tracking records untouched."""
    before = debug.registers()
    assert _ip(before) == ip and _word(before, "cs") == _word(before, "ds") == psp
    changes = debug.project.db.total_changes
    state = diagnostics(workspace, debug, qemu=qemu)
    if qemu:
        assert state == NO_TRACKER
        process = process_view(workspace, debug)
        assert process["state"] == "active" and process["psp_segment"] == psp
        mapping = process["source_mapping"]
        assert mapping["live"] is True
        assert mapping["source_sha256"] == mapping["observed_module_sha256"] == SOURCE_HASH
        assert mapping["live_ranges"] == [dict(runtime_address=psp * 16 + 0x100,
                                               project_address=0x10100, length=len(PROGRAM))]
        evidence = process["capture_epoch"]
    else:
        evidence = dos_mapping(debug, state)
    assert debug.project.db.total_changes == changes
    assert debug.registers() == before
    return evidence


def run_to(debug, qemu, psp, ip):
    # The legacy breakpoint API takes a project address. QEMU uses the guest.
    base = (psp if qemu else 0x1000) * 16
    point = debug.breakpoint(base + ip)["breakpoint_id"]
    result = debug.run(timeout_ms=10000, **({} if qemu else {"fast_forward": True}))
    assert result["outcome"] == "breakpoint", result
    assert _ip(debug.registers()) == ip
    debug.delete_breakpoint(point)


def exercise(directory, runtime, qemu):
    game = directory / "game"
    game.mkdir(parents=True)
    binary = game / "TRACK.COM"
    binary.write_bytes(PROGRAM)
    db = directory / "tracking.fdb"
    with Project.create(db, binary, image="com") as project:
        project.analyze(max_instructions=64)
    options = (dict(_qemu_launch_options(runtime), qemu_checkpoint_tool=runtime["tool"])
               if qemu else {"backend": "dosbox"})
    workspace = DebugWorkspace()
    owners = []
    try:
        launched = success(workspace, db, "debug-launch",
                           executable=str(runtime["qemu" if qemu else "dosbox"]),
                           game_dir=str(game), **options)
        run = launched["run"]
        debug = workspace.sessions[run]
        owners.append(_owned_process(debug, qemu=qemu))
        initial_session = debug.session_id
        psp = _word(debug.registers(), "cs")
        assert psp > 1
        check_routes(workspace, debug, qemu=qemu)
        entry = observe_stop(workspace, debug, qemu, psp, 0x100)
        run_to(debug, qemu, psp, SAVED_IP)
        saved_point = observe_stop(workspace, debug, qemu, psp, SAVED_IP)
        original_ax = _word(debug.registers(), "ax", "eax", "rax")
        assert original_ax == 0x1234
        saved = debug.save_state()
        assert debug.project.debug_state_info(saved["artifact"])["sha256"] == saved["sha256"]
        run_to(debug, qemu, psp, NEXT_IP)
        next_point = observe_stop(workspace, debug, qemu, psp, NEXT_IP)
        next_bx = _word(debug.registers(), "bx", "ebx", "rbx")
        assert next_bx == 0x5679
        if qemu:
            assert entry == saved_point == next_point
        else:
            assert entry[0] == saved_point[0] == next_point[0]
            assert entry[2].isdisjoint(saved_point[2]) and saved_point[2].isdisjoint(next_point[2])
            bindings = debug.project.runtime_mappings(entry[0], at=entry[1])["bindings"]
            assert all(b["closed"] is not None and b["closed"] <= saved_point[1] for b in bindings)
        loaded = debug.load_state(saved["artifact"])
        owners.append(_owned_process(debug, qemu=qemu))
        assert loaded["sha256"] == saved["sha256"]
        restored = observe_stop(workspace, debug, qemu, psp, SAVED_IP)
        assert _word(debug.registers(), "ax", "eax", "rax") == original_ax
        if qemu:
            assert owners[0] is not owners[1] and owners[0].poll() == 0
            assert debug.session_id != initial_session
            assert loaded["source_binding_restored"] and loaded["capture_epoch"] == restored != entry
        else:
            assert owners[0] is owners[1] and debug.session_id == initial_session
            assert loaded["dos_process_identity_bound"] is True
            assert restored[0] != entry[0] and restored[2].isdisjoint(next_point[2])
            retired(debug.project, entry)
            old_epoch = debug.project.runtime_mappings(entry[0])["task"]["capture_epoch"]
            new_epoch = debug.project.runtime_mappings(restored[0])["task"]["capture_epoch"]
            assert old_epoch != new_epoch
        result = debug.run(timeout_ms=10000, **({} if qemu else {"fast_forward": True}))
        code = _exit_code(result, qemu=qemu)
        assert code == 37
        terminal = diagnostics(workspace, debug, qemu=qemu)
        if qemu:
            assert terminal == NO_TRACKER
            exited = process_view(workspace, debug)
            assert exited["state"] == "exited" and exited["capture_epoch"] != restored
            assert exited["termination"]["psp_segment"] == psp
            assert exited["source_mapping"]["status"] == "invalidated-on-process-exit"
            assert exited["source_mapping"]["live"] is False
            assert exited["source_mapping"]["live_ranges"] == []
        else:
            assert terminal["closed"] and terminal["state"] == "closed"
            assert not terminal["current_bindings"] and not terminal["task_incarnations"]
            assert int(result["session"]["stop_reason"]["guest_exit"]["psp"], 16) == psp
            retired(debug.project, restored)
        receipt = success(workspace, db, "debug-stop", run=run)
        assert receipt["closed"] and receipt["process_reaped"]
        refused(workspace, db, "debug-tracking", FOREIGN_RUN, run=run)
        assert debug.tracking_status() == terminal
    finally:
        workspace.close()
        assert all(owner.poll() is not None for owner in owners)
        assert binary.read_bytes() == PROGRAM
        assert digest(runtime["boot_image"]) == runtime["boot_sha256"]
        assert digest(runtime["boot"]["image"]) == runtime["boot"]["prepared_sha256"]
    with Project(db) as project:
        assert project.meta["source_sha256"] == SOURCE_HASH
        if not qemu:
            retired(project, entry)
            retired(project, restored)
    return original_ax, next_bx, code


def test_paired_tracking_lifetime(tmp_path, paired_tracking_inputs, record_property):
    runtime = paired_tracking_inputs
    record_property("authored_com_sha256", SOURCE_HASH)
    legacy = exercise(tmp_path / "legacy", runtime, False)
    native = exercise(tmp_path / "native", runtime, True)
    assert legacy == native == (0x1234, 0x5679, 37)
