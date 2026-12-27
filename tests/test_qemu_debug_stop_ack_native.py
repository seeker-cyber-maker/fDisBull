"""Exercise the first event read after a real FreeDOS entry trap.

The live check samples normal scheduling. The separate producer ordering
experiment is needed to distinguish an early packet from a settled stop.
"""
from copy import deepcopy
import json
import os

import pytest

from fdisbull.cli import respond
from fdisbull.debugger import DebugWorkspace
from fdisbull.project import Project
from fdisbull.qemu_control import QemuControl
from fdisbull.qemu_pending_events import COMMAND
from support.dos_process_fixture import BASELINE_CONFIG, digest, prepare_dos_baseline
from test_qemu_dos_workloads_native import _workload_inputs
from test_qemu_dosbox_parity_native import _ip, _word, _qemu_launch_options


@pytest.mark.parametrize("clock", ["virtual", "instruction", "standard"])
def test_first_public_status_consumes_one_matching_event_reply(tmp_path, monkeypatch, clock,
                                                              record_property):
    if os.environ.get("FDISBULL_REQUIRE_QEMU_DEBUG_STOP_ACK") != "1":
        pytest.skip("Select the native debug stop and event delivery profile explicitly")
    assert os.environ.get("FDISBULL_REQUIRE_QEMU_DOS_OS") == "1"
    runtime = _workload_inputs(paired=False)
    runtime["boot"] = prepare_dos_baseline(
        runtime["boot_image"], tmp_path / "baseline.img", runtime["mcopy"],
        config=b"SWITCHES=/F\r\n" + BASELINE_CONFIG)
    game = tmp_path / "work"
    game.mkdir()
    source = game / "STATUS.COM"
    program = bytes.fromhex("b8254c cd21")
    source.write_bytes(program)
    database = tmp_path / "entry.fdb"
    with Project.create(database, source, image="com") as project:
        project.analyze(max_instructions=12)
    options = dict(_qemu_launch_options(runtime), executable=str(runtime["qemu"]),
                   game_dir=str(game), qemu_clock=clock)
    if clock == "virtual":
        options["qemu_retrace"] = "precise"

    workspace = DebugWorkspace()

    def invoke(method, **params):
        message = dict(method=method, params=dict(project=str(database), **params))
        reply = json.loads(json.dumps(respond(message, debugger=workspace), allow_nan=False))
        assert reply["ok"], reply
        return reply["result"]

    # Observe the real transport without changing its arguments, errors or result.
    original = QemuControl.call
    cuts = []

    def capture(control, operation, *args, **kwargs):
        if operation != COMMAND:
            return original(control, operation, *args, **kwargs)
        cuts.append(None)
        result = original(control, operation, *args, **kwargs)
        cuts[-1] = deepcopy(result)
        return result

    try:
        with monkeypatch.context() as patch:
            patch.setattr(QemuControl, "call", capture)
            status = invoke("debug-launch", **options)
        assert status["state"] == "stopped" and status["native_state"]["status"] == "debug"
        assert len(cuts) == 1 and cuts[0] is not None
        batch, = cuts
        events = batch.pop("events")
        assert status["pending_events"] == batch
        assert batch["event-count"] == len(events) and batch["status"] == "debug"
        assert batch["monitor-id"] and batch["monitor-epoch"] >= 1
        run = status["run"]
        assert list(workspace.sessions) == [run]
        owner = workspace.sessions[run].vm.process
        entry = invoke("debug-registers", run=run)
        assert _ip(entry) == 0x100 and _word(entry, "cs") == _word(entry, "ds") == _word(entry, "ss")
        result = invoke("debug-run", run=run, timeout_ms=5000)
        assert result["outcome"] == "guest_exit"
        assert result["process"]["termination"]["code"] == 37
        record_property("initial_event_count", len(events))
        record_property("guest_exit", 37)
        record_property("qemu_sha256", digest(runtime["qemu"]))
        record_property("boot_sha256", runtime["boot_sha256"])
    finally:
        workspace.close()
    assert owner.poll() == 0 and not workspace.sessions
    assert digest(runtime["boot_image"]) == runtime["boot_sha256"]
    assert digest(runtime["boot"]["image"]) == runtime["boot"]["prepared_sha256"]
    assert source.read_bytes() == program
