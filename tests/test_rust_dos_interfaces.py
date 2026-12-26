"""Foreground routes must preserve the DOS keyword contract on both backends."""

from inspect import Parameter, signature
import json
import os
from types import SimpleNamespace

import pytest

from fdisbull.cli import METHODS, invoke, parser, respond
from fdisbull.debugger import DebugSession, DebugWorkspace
from fdisbull.project import Project
from fdisbull.rust_dos_backend import RustDOSSession


class DispatchRecorder:
    """Discover the actual workspace target without launching the guest."""

    def __init__(self, path):
        self.project = SimpleNamespace(path=path)

    def workspace_read(self, *, path):
        # Only the retained workspace adapter transforms a byte-valued result.
        return {"path": path, "data": bytes([0, 0x80, 0xFF])}

    def __getattr__(self, name):
        return lambda **options: (name, options)


def test_public_dos_routes_preserve_keywords(tmp_path):
    db = tmp_path.resolve() / "test.fdb"
    workspace = DebugWorkspace()
    workspace.sessions["test"] = DispatchRecorder(db)
    shared = set()
    for method, help_text in METHODS.items():
        if not method.startswith("debug-") or not help_text.split(";")[-1].strip().startswith("run"):
            continue
        if method in {"debug-events", "debug-run-async", "debug-run-result", "debug-stop"}:
            continue  # Offline history, ScummVM-only operations and session teardown.
        params = dict(project=str(db), run="test")
        if method == "debug-workspace-read":
            # A native workspace read has a binary reply rather than the
            # recorder's normal (name, kwargs) pair. Test that wire conversion.
            assert not hasattr(DebugSession, "workspace_read")
            assert invoke(method, dict(params, path="fixture"), workspace) == {
                "path": "fixture", "data_hex": "0080ff",
            }
            continue
        target, _ = invoke(method, params, workspace)
        if not hasattr(DebugSession, target):
            continue
        shared.add(target)
        reference = signature(getattr(DebugSession, target))
        rust = signature(getattr(RustDOSSession, target))
        values = {name: {"field": "room", "op": "eq", "value": 1} if name == "context" else name
                  for name in reference.parameters if name != "self"}
        reference.bind(None, **values)
        rust.bind(None, **values)
        called, received = invoke(method, dict(params, **values), workspace)
        assert (called, received) == (target, values), method
        required = {k: v for k, v in values.items() if reference.parameters[k].default is Parameter.empty}
        rust.bind(None, **required)
    assert "tracking_status" in shared
    assert {"click_frame", "trace_until", "step", "macro", "move", "breakpoint", "run", "memory_snapshot",
            "timeline_advance", "restore_experiment", "cpu_delta_rewind", "spatial_action"} <= shared


def test_fork_boot_budget_is_selectable():
    args = parser().parse_args(["debug-fork-state", "room.fdb", "entry", "--backend", "rust-dos",
                                "--executable", "rust-dos", "--game-dir", "game", "--boot-timeout-ms", "30000"])
    assert args.boot_timeout_ms == 30000 and args.backend == "rust-dos"


@pytest.mark.parametrize("backend", [None, "rust-dos"])
def test_portable_step_grammar_rejects_ambiguous_requests(backend):
    from fdisbull.debug_script import validate_script
    script = {"format": "fdisbull-script-1", "steps": [
        {"op": "step"}, {"op": "step", "mode": "over"},
    ]}
    if backend:
        script["backend"] = backend
    validate_script(script)
    for fields in ({"mode": "out"}, {"count": 2}, {"count": True}, {"count": None},
                   {"timeout_ms": False}, {"mode": None}):
        invalid = {"op": "step", "mode": "over", **fields}
        with pytest.raises(ValueError):
            validate_script({**script, "steps": [{"op": "step"}, invalid]})


def test_step_is_not_inherited_by_an_unqualified_dos_transport():
    from fdisbull.debug_script import validate_script
    from fdisbull.dos_qemu import DOSQemuSession
    other = object.__new__(DOSQemuSession)
    other.metadata = {"backend": "dosbox-qemu"}
    assert "step" not in other.script_operations
    with pytest.raises(ValueError, match="transport"):
        validate_script({"format": "fdisbull-script-1", "steps": [{"op": "step"}]}, session=other)


@pytest.mark.parametrize("backend,executable", [("dosbox", "FDISBULL_DOSBOX"), ("rust-dos", "RUST_DOS_BIN")])
def test_foreground_step_over_preserves_the_pending_store(tmp_path, backend, executable):
    if not os.environ.get(executable):
        pytest.skip("the selected DOS backend is required")
    game = tmp_path / "guest"
    game.mkdir()
    image = game / "SUM.COM"
    # 0100 MOV AX,9. 0103 CALL 010b. 0106 MOV [0110],AX. 010b INC AX, RET.
    image.write_bytes(bytes.fromhex("b80900 e80500 a31001 ebfe 40 c3 909090 0000"))
    db = tmp_path / "sum.fdb"
    with Project.create(db, image, image="com") as project:
        project.analyze()
    workspace = DebugWorkspace()
    params = {}

    def request(method, *, ok=True, **args):
        message = {"id": 5, "method": method, "params": {**params, **args}}
        reply = respond(json.loads(json.dumps(message)), str(db), workspace)
        assert reply["ok"] is ok and reply["id"] == 5, reply
        return reply["result" if ok else "error"]

    try:
        started = request("debug-launch", backend=backend, executable=os.environ[executable],
                          game_dir=str(game), deterministic=backend == "rust-dos")
        params["run"] = started["run"]
        assert request("debug-step", mode="over", count=2, ok=False)["type"] == "ValueError"
        assert request("debug-registers")["project_address"] == "0x10100"
        first = request("debug-step")
        assert first["completed"] is True and first["mode"] == "into" and first["outcome"] == "step"
        assert first["steps"] == first["requested_steps"] == 1
        assert request("debug-registers")["project_address"] == "0x10103"
        step = request("debug-step", mode="over", timeout_ms=5000)
        assert step["completed"] is True and step["steps"] == 1 and step["mode"] == "over"
        before = request("debug-registers")
        assert before["project_address"] == "0x10106" and int(before["general"]["eax"], 16) & 0xffff == 10
        assert request("debug-memory", address="1000:0110", length=2)["hex"] == "0000"
        assert request("debug-step", mode="into")["completed"] is True
        assert request("debug-memory", address="1000:0110", length=2)["hex"] == "0a00"
        request("debug-stop")
    finally:
        workspace.close()


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
def test_native_foreground_access_and_restore(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "READ.COM"
    # AX <- [0120], [0122] <- AX, loop. Both MOVs use the original DOS DS.
    binary.write_bytes(bytes.fromhex("a1 20 01 a3 22 01 eb fe").ljust(32, b"\0") + b"AB\0\0")
    db = tmp_path / "room.fdb"
    with Project.create(db, binary, image="com") as project:
        project.analyze()

    workspace = DebugWorkspace()
    params = {}

    def send(method, *, ok=True, **options):
        request = dict(method=method, id=method, params=dict(params, **options))
        reply = respond(json.loads(json.dumps(request)), str(db), workspace)
        assert reply["ok"] is ok and reply["id"] == method, reply
        return reply["result" if ok else "error"]

    try:
        launch = send("debug-launch", backend="rust-dos", deterministic=True, fair_play=True,
                      executable=os.environ["RUST_DOS_BIN"], game_dir=str(game))
        params["run"] = launch["run"]
        capabilities = send("debug-status")["capabilities"]
        assert capabilities["fast_forward"] and not capabilities["fast_forward_scope"]["native_toggle"]
        assert capabilities["input"]["guest_tick_ms"] == 10
        assert capabilities["input"]["default_text_pacing"] == "guest_ticks"
        assert capabilities["draw_sampling"] == ["guest-ms", "step"]
        assert capabilities["instruction_breakpoints"]["enter_levels"] == list(range(32))
        assert send("debug-timeline-status")["max_step_samples_per_draw"] == 4096
        assert send("debug-frame-advance", sampling="step", max_steps=0, ok=False)["type"] == "ValueError"
        assert "layered" in capabilities["instruction_breakpoints"]["views"]
        assert not capabilities["code_layers"]["native_fetch_overlay"]
        assert send("debug-contexts")["selected"] == "dos-cpu"
        assert send("debug-spatial-policy")["fair_play"]
        assert send("debug-registers", context="dos-cpu")["ip"] == "0100"
        assert send("debug-registers", context="unknown", ok=False)["type"] == "ValueError"
        checkpoint = send("debug-save-state")
        for access, address, changed in (("r", "1000:0120", False), ("rw", "1000:0122", True)):
            point = send("debug-breakpoint", address=address, access=access, length=2, view="instruction")
            hit = send("debug-run", timeout_ms=5000, stop_on_hook=True)
            assert hit["outcome"] == "breakpoint" and hit["breakpoint_id"] == point["breakpoint_id"]
            evidence = hit["stop_reason"]["data_access"]
            assert evidence["changed"] is changed and evidence["after_hex"] == "4142"
            assert not evidence["hardware_bus_observed"]
            send("debug-delete-breakpoint", breakpoint_id=point["breakpoint_id"])
        assert send("debug-memory", address="1000:0122", length=2)["hex"] == "4142"
        send("debug-load-state", artifact=checkpoint["artifact"], expected_sha256="0" * 64, ok=False)
        assert send("debug-memory", address="1000:0122", length=2)["hex"] == "4142"
        send("debug-load-state", artifact=checkpoint["artifact"], expected_sha256=checkpoint["sha256"])
        assert send("debug-memory", address="1000:0122", length=2)["hex"] == "0000"
        watch = send("debug-watchpoint", address="1000:0122", access="w", length=2)
        send("debug-delete-watchpoint", watchpoint_id=watch["watchpoint_id"])
        assert send("debug-stop")["process_reaped"]
        assert send("debug-status", ok=False)["type"] == "ValueError"
    finally:
        workspace.close()


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
def test_foreground_rep_count_boundaries_preserve_native_stop_and_restore(tmp_path):
    game = tmp_path / "guest"
    game.mkdir()
    program = game / "COPY.COM"
    program.write_bytes(bytes.fromhex("be4001 bf4801 b90500 f3a4 ebfe").ljust(64, b"\0")
                        + b"HELLO...xxxxx")
    db = tmp_path / "copy.fdb"
    with Project.create(db, program, image="com") as project:
        project.analyze()

    workspace = DebugWorkspace()
    params = {}

    def call(method, **kwargs):
        payload = dict(method=method, id=method, params={**params, **kwargs})
        response = respond(json.loads(json.dumps(payload)), str(db), workspace)
        assert response["ok"] and response["id"] == method, response
        return response["result"]

    try:
        launch = call("debug-launch", backend="rust-dos", deterministic=True,
                      executable=os.environ["RUST_DOS_BIN"], game_dir=str(game))
        params["run"] = launch["run"]
        point = call("debug-breakpoint", address="1000:0148", length=5, access="w", view="rep-boundary",
                     rep_boundaries=[dict(address="1000:0109", remaining_cx=2)])
        assert not point["timing_reproduced"] and point["rep_boundaries"] == [
            {"address": "0x10109", "remaining_cx": 2}]
        plan = {"format": "fdisbull-script-1", "backend": "rust-dos", "steps": [
            {"op": "run", "as": "cut", "expect": "breakpoint"},
            {"op": "assert", "value": "$cut.stop.trigger", "equals": "watchpoint"},
            {"op": "assert", "value": "$cut.stop.native_restart", "equals": False},
            {"op": "assert", "value": "$cut.native_stop.reason", "equals": "step"},
            {"op": "memory", "address": "1000:0148", "length": 5, "as": "first"},
            {"op": "assert", "value": "$first.hex", "equals": b"HELxx".hex()},
            {"op": "step", "count": 1, "as": "end"},
            {"op": "assert", "value": "$end.stop.registers_stage", "equals": "after-access"}]}
        baseline = call("debug-save-experiment", name="partial REP", script=plan)
        for n in range(2):
            if n:
                binding = call("debug-restore-experiment", experiment=baseline["artifact"])
                replacement = binding["controls"]["breakpoints"][point["breakpoint_id"]]
                assert replacement["rep_boundaries"] == point["rep_boundaries"]
                assert replacement["breakpoint_id"] != point["breakpoint_id"]
            report = call("debug-script", script=plan, timeout_ms=20000)
            assert report["ok"], report["error"]
            cut = report["steps"][0]["result"]
            assert cut["stop"]["native_fetch"] is True and cut["native_restart"] is False
            assert cut["rep_restarts"][0]["remaining_cx"] == 2
            assert call("debug-memory", address="1000:0148", length=5)["hex"] == b"HELLO".hex()
        assert call("debug-stop")["process_reaped"]
    finally:
        workspace.close()
