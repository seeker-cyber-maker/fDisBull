"""Checked Rust-DOS controls and paused baseline/layer trials."""

import os

import pytest

from fdisbull.project import Project


@pytest.fixture
def machine(tmp_path, request):
    if not os.environ.get("RUST_DOS_BIN"):
        pytest.skip("requires RUST_DOS_BIN")
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "TRIAL.COM"
    # MOV AX,1111h / MOV [0120h],AX / INC AX / JMP back to store
    binary.write_bytes(getattr(request, "param", bytes.fromhex("b81111 a32001 40 ebfa") + bytes(48)))
    with Project.create(tmp_path / "test.fdb", binary, image="com") as project:
        project.analyze(max_instructions=16)
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos",
                              deterministic=True) as debug:
            yield debug


def route(*steps):
    return {"format": "fdisbull-script-1", "backend": "rust-dos", "steps": list(steps)}


def test_untracked_controls_refused(machine):
    bp = machine.breakpoint("1000:0107")
    watch = machine.watchpoint("1000:0120", length=2)
    assert machine._native_control_ids() == {bp["breakpoint_id"], watch["watchpoint_id"]}
    machine.probe.remove_watchpoint(watch["watchpoint_id"][3:])
    machine.probe.add_watchpoint(watch["address"], length=1)
    with pytest.raises(ValueError, match="Untracked"):
        machine._native_control_ids()
    machine.delete_watchpoint(watch["watchpoint_id"])
    machine.probe.add_breakpoint("1000:0123", once=True)
    with pytest.raises(ValueError, match="Untracked"):
        machine._native_control_ids()


def test_checked_restore_bindings_and_file_drift(machine):
    first = machine.breakpoint("1000:0103")["breakpoint_id"]
    second = machine.breakpoint("1000:0107")["breakpoint_id"]
    watch = machine.watchpoint("1000:0120", length=2)["watchpoint_id"]
    expected = machine.controls()
    saved = machine.save_experiment("controls", script=route({"op": "registers"}))
    machine.delete_breakpoint(first)
    machine.delete_watchpoint(watch)
    machine.step()
    changed = machine.game_dir / "CHANGED.DAT"
    changed.write_bytes(b"new")
    with pytest.raises(ValueError, match="unchanged"):
        machine.restore_experiment(saved["artifact"])
    assert machine.registers()["ip"] == "0103" and machine._native_control_ids() == {second}
    changed.unlink()
    restored = machine.restore_experiment(saved["artifact"])
    assert machine.registers()["ip"] == "0100" and machine.controls() == expected
    bindings = restored["controls"]["breakpoints"]
    assert all(bindings[key]["breakpoint_id"] == key for key in (first, second, watch))
    assert bindings[watch]["length"] == 2
    assert machine.run()["outcome"] == "breakpoint"
    assert machine.run()["outcome"] == "watchpoint"


def test_partial_rearm_closes_session(machine, monkeypatch):
    machine.breakpoint("1000:0107")
    machine.watchpoint("1000:0120", length=2)
    saved = machine.save_experiment("failure", script=route({"op": "registers"}))

    def refuse(*args, **kwargs):
        raise ValueError("watchpoint refused")

    monkeypatch.setattr(machine.probe, "add_watchpoint", refuse)
    with pytest.raises(ValueError, match="watchpoint refused"):
        machine.restore_experiment(saved["artifact"])
    assert machine.closed and not machine.project._live_debuggers


def test_baseline_and_ram_layer_observations(machine):
    layer = machine.project.debug_layer("alternate", kind="ram", patches=[
        {"address": "1000:0101", "expected_hex": "1111", "data_hex": "2222"}])["layer"]
    bp = machine.breakpoint("1000:0107")["breakpoint_id"]
    watch = machine.watchpoint("1000:0120", length=2)["watchpoint_id"]
    script = route(
        {"op": "trace", "count": 1},
        {"op": "registers"},
        {"op": "run", "expect": "watchpoint"},
        {"op": "memory", "address": "1000:0120", "length": 2},
        {"op": "delete-breakpoint", "breakpoint_id": f"$controls.breakpoints.{watch}.breakpoint_id"},
        {"op": "run", "expect": "breakpoint"},
        {"op": "delete-breakpoint", "breakpoint_id": f"$controls.breakpoints.{bp}.breakpoint_id"},
    )
    saved = machine.save_experiment("two routes", script=script,
                                    observations=[{"address": "1000:0120", "length": 2}])
    expected = machine.controls()
    for stack in ([], [layer]):
        result = machine.compare_experiment(saved["artifact"], layers=stack, timeout_ms=15000)
        assert result["ok"], (result["error"], (result["baseline"] or {}).get("script_error"))
        diff = result["comparison"]
        assert diff["observed_difference"] == bool(stack), diff
        if stack:
            assert diff["memory"][0]["baseline_hex"] == "1111"
            assert diff["memory"][0]["layer_hex"] == "2222"
            assert diff["traces"][0]["first_observed_difference"]["index"] == 0
            assert any(item["op"] == "run" for item in diff["steps"])
        assert result["baseline_restored"] and machine.controls() == expected
        assert machine.memory("1000:0120", length=2)["hex"] == "0000"
        assert machine.layers()["active"] == []


def test_failed_trial_restores_controls_and_guest(machine):
    bp = machine.breakpoint("1000:0107")["breakpoint_id"]
    script = route({"op": "delete-breakpoint", "breakpoint_id": f"$controls.breakpoints.{bp}.breakpoint_id"},
                   {"op": "step"}, {"op": "assert", "value": "failed", "equals": "expected"})
    saved = machine.save_experiment("failing", script=script)
    result = machine.compare_experiment(saved["artifact"], layers=[])
    assert not result["ok"] and result["comparison"] is None
    assert result["error"]["type"] == "ScriptFailure" and result["baseline_restored"]
    assert machine.registers()["ip"] == "0100"
    assert machine._native_control_ids() == {bp}


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
def test_native_restart_control_restore(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "RESTART.COM"
    binary.write_bytes(bytes.fromhex("90 40 ebfd"))
    path = tmp_path / "restart.fdb"
    with Project.create(path, binary, image="com") as project:
        project.analyze(max_instructions=4)
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos") as debug:
            bp = debug.breakpoint("1000:0101")
            expected = debug.controls()
            route_id = project.debug_save_script("resume", route({"op": "run"}))["script_id"]
            saved = debug.save_experiment("restart", script_id=route_id)
    with Project(path) as project:
        info = project.debug_experiment_info(saved["artifact"])
        assert info["controls"] == expected
        assert info["trace_semantics"] == "rust-dos-native-pre-execution-fetch"
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos") as debug:
            restored = debug.restore_experiment(saved["artifact"])
            assert bp["breakpoint_id"] in restored["controls"]["breakpoints"]
            result = debug.run()
            assert result["outcome"] == "breakpoint"
            assert debug.registers()["ip"] == "0101"


def test_hook_hit_count_restored(machine):
    hook = machine.hook("1000:0103", actions=[{"op": "layers", "layers": []}],
                        once=False, max_hits=3)
    result = machine.run(stop_on_hook=True)
    assert result["outcome"] == "hook"
    assert machine.hooks()["hooks"][0]["hits"] == 1
    saved = machine.save_experiment("hook", script=route({"op": "registers"}))
    machine.delete_hook(hook["hook"])
    restored = machine.restore_experiment(saved["artifact"])
    binding = restored["controls"]["hooks"][hook["hook"]]
    assert binding["hook"] != hook["hook"] and binding["hits"] == 1
    assert machine.hooks()["hooks"][0]["hits"] == 1
    assert machine.run(stop_on_hook=True)["hook_hits"][0]["hit"] == 2


def test_checkpoint_refuses_guest_overwritten_layer_before_save(machine, monkeypatch):
    layer = machine.project.debug_layer("data", kind="ram", patches=[
        {"address": "1000:0120", "expected_hex": "0000", "data_hex": "2222"}])["layer"]
    machine.layers([layer])
    machine.step()
    machine.step()
    assert machine.memory("1000:0120", length=2)["hex"] == "1111"
    with monkeypatch.context() as patch:
        patch.setattr(machine.probe, "save_state", lambda *_: pytest.fail("unrestorable save"))
        with pytest.raises(ValueError, match="layer RAM changed"):
            machine.save_state()
        with pytest.raises(ValueError, match="layer RAM changed"):
            machine.save_experiment("stale", script=route({"op": "registers"}))
    machine.layers([], conflict="keep_changed")
    saved = machine.save_state()
    machine.load_state(saved["artifact"])
    assert machine.memory("1000:0120", length=2)["hex"] == "1111"


def test_checkpoint_layer_definitions_checked_before_native_restore(machine, monkeypatch):
    from copy import deepcopy

    def make_layer(name, data, kind="ram"):
        return machine.project.debug_layer(name, kind=kind, patches=[
            {"address": "1000:0101", "expected_hex": "1111", "data_hex": data}])["layer"]

    first, last = make_layer("first", "2222"), make_layer("last", "3333")
    overlay = make_layer("overlay", "4444", "execute")
    machine.layers([first, last])
    checkpoint = machine._capture_native_checkpoint()
    state = checkpoint["metadata"]["layer_state"]
    assert machine._checkpoint_layer_bytes(dict(state, active=[first, overlay, last])) == {
        0x10101: 0x33, 0x10102: 0x33}
    machine.layers([])
    with monkeypatch.context() as patch:
        patch.setattr(machine.probe, "load_state", lambda *a, **kw: pytest.fail("invalid native restore"))
        for changes in ({"active": [last, first]}, {"active": [first, first, last]},
                        {"ram_base": {}}, {"ram_applied": {}},
                        {"ram_applied": {**state["ram_applied"], "0x10101": 0x22}}):
            bad = deepcopy(checkpoint["metadata"])
            bad["layer_state"].update(changes)
            with pytest.raises(ValueError, match="layer"):
                machine._restore_native_checkpoint(dict(checkpoint, metadata=bad))
    machine._restore_native_checkpoint(checkpoint)
    assert machine.layers()["active"] == [first, last]
    assert machine.memory("1000:0101", length=2)["hex"] == "3333"


# Copy five bytes to 0120. DOSBox-X grouping exposes a stop after four.
_COPY = bytes.fromhex("be 3001 bf 2001 b9 0500 fc f3a4 ebfe").ljust(48, b"\0") + b"HELLO"


@pytest.mark.parametrize("machine", [_COPY], indirect=True)
@pytest.mark.parametrize("view,expected", [("instruction", "48454c4c4f"), ("dosbox-rep", "48454c4c00"),
                                           ("rep-element", "4800000000")])
def test_access_experiment_rebinds_and_compares(machine, view, expected, monkeypatch):
    s = machine
    keys = [s.breakpoint("1000:0120", length=5, access=mode, view=view)["breakpoint_id"]
            for mode in ("w", "rw")]
    controls = s.controls()
    assert [p["key"] for p in controls["breakpoints"]] == keys and not controls["hooks"]
    script = route({"op": "step", "count": 1},
                   {"op": "run", "expect": "breakpoint", "as": "hit"},
                   {"op": "assert", "value": "$hit.breakpoint_id",
                    "equals": f"$controls.breakpoints.{keys[0]}.breakpoint_id"},
                   {"op": "delete-breakpoint", "breakpoint_id": f"$controls.breakpoints.{keys[1]}.breakpoint_id"})
    saved = s.save_experiment("copy", script=script, observations=[{"address": "1000:0120", "length": 5}])
    for key in keys:
        s.delete_breakpoint(key)
    layer = s.project.debug_layer("alternate", kind="ram", patches=[
        {"address": "1000:0120", "expected_hex": "00", "data_hex": "22"}])["layer"]
    with monkeypatch.context() as patch:
        patch.setattr(s.probe, "load_state", lambda *a, **kw: pytest.fail("unisolated load"))
        with pytest.raises(ValueError, match="empty comparison"):
            s.compare_experiment(saved["artifact"], layers=[layer])
    result = s.compare_experiment(saved["artifact"], layers=[])
    assert result["ok"], (result["error"], (result["baseline"] or {}).get("script_error"))
    assert not result["comparison"]["observed_difference"]
    assert result["baseline"]["memory"][0]["hex"] == expected
    step, run = result["baseline"]["observations"]
    assert step["op"] == "step" and step["value"]["checked"]["steps"] == 1
    stop = run["value"]["checked"]
    assert stop["matches"] == [[1], [1]] and stop["view"] == view
    assert stop["operands"][1]["after_hex"] == expected[:2 * stop["operands"][1]["length"]]
    assert bool(stop["restarts"]) == (view != "instruction")
    rebound = [result["restored_controls"]["breakpoints"][key]["breakpoint_id"] for key in keys]
    assert set(keys).isdisjoint(rebound)
    assert [p["key"] for p in s.controls()["breakpoints"]] == rebound
    assert not s._native_control_ids()
    assert s.run()["stop_reason"]["breakpoint_ids"] == rebound


def test_access_experiment_refuses_external_control_and_wrong_binding(machine, monkeypatch):
    s = machine
    point = s.breakpoint("1000:0120", access="w", view="instruction")
    saved = s.save_experiment("access", script=route({"op": "registers"}))
    s.probe.add_breakpoint("1000:0107")
    with pytest.raises(ValueError, match="Untracked"):
        s.restore_experiment(saved["artifact"])
    assert point["breakpoint_id"] in s._access_points
    s.probe.remove_breakpoint("1000:0107")
    add = s.breakpoint

    def wrong_binding(**params):
        return dict(add(**params), breakpoint_id=point["breakpoint_id"])

    monkeypatch.setattr(s, "breakpoint", wrong_binding)
    with pytest.raises(ValueError, match="readback mismatch"):
        s.restore_experiment(saved["artifact"])
    assert s.closed


def test_checked_execution_and_access_rebind_together(machine):
    s = machine
    keys = [s.breakpoint("1000:0106", access="x", view="instruction")["breakpoint_id"],
            s.breakpoint("1000:0120", access="w", view="instruction")["breakpoint_id"]]
    saved = s.save_experiment("combined", script=route({"op": "run", "expect": "breakpoint"}))
    bindings = s.restore_experiment(saved["artifact"])["controls"]["breakpoints"]
    rebound = [bindings[k]["breakpoint_id"] for k in keys]
    assert bindings[keys[0]]["bytes_verified"]
    stop = s.run()["stop_reason"]
    assert stop["breakpoint_ids"] == rebound
    assert stop["execution_breakpoint_ids"] == rebound[:1]
    assert stop["data_access"]["after_hex"] == "1111"


def test_checked_comparison_preserves_transient_operand_differences():
    from copy import deepcopy
    from fdisbull.debug_experiments import _stop_value

    initial = dict(backend="rust-dos", outcome="breakpoint", status={"stop": {"reason": "step"}},
                   steps=1, access_view="dosbox-rep", rep_restarts=[{"executed": 4, "restart_state_seq": 5}],
                   stop_reason={"matched_operand_indices": {"access:a": [1]},
                                "data_accesses": [dict(access="r", before_hex="ff"),
                                                  dict(access="w", after_hex="ff", rep_restart={"step_stop_seq": 1})]})
    second = deepcopy(initial)
    second["rep_restarts"][0]["restart_state_seq"] = 19
    second["stop_reason"]["data_accesses"][1]["rep_restart"]["step_stop_seq"] = 12
    second["stop_reason"]["matched_operand_indices"] = {"access:b": [1]}
    assert _stop_value(initial) == _stop_value(second)
    second["stop_reason"]["data_accesses"][0]["before_hex"] = "00"
    assert _stop_value(initial) != _stop_value(second)
