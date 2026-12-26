"""Opt-in Rust-DOS controls, from launch negotiation to restored checkpoints."""

import json
import os
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from fdisbull import cli
from fdisbull.debugger import DebugWorkspace
from fdisbull.project import Project
from fdisbull.rust_dos_backend import RustDOSSession
from fdisbull.rust_dos_checkpoints import state_info
from fdisbull.rust_dos_probe import RustDOSProbe, RustDOSProbeError
from test_rust_dos_forks import source


BASE = ["ops", "if_state_seq"]
FEATURES = ["next_draw", "next_retrace_v1", "frame_tap_v1", "deterministic_fast_resume",
            "step_fetch_accumulator_v1", "run_data_range_v1", "run_data_multi_v1", "run_data_addr32_v1",
            "step_fetch_store_v1", "step_fetch_alu_imm_v1", "run_data_far16_v1", "next_render_v1",
            "step_fetch_reg_v1", "run_data_index32_v1", "kbc_delivery_v1",
            "step_fetch_mov_imm_v1", "step_fetch_integer_v1", "step_data_moffs_v1", "run_data_rep_group_v1"]
OFFER = dict(name="rust-dos", api_version=1, instance="0123456789abcdef", features=BASE + FEATURES + ["future"])
FORK = os.environ.get("FDISBULL_NATIVE_RUST_DOS_BIN")
STOCK = os.environ.get("RUST_DOS_BIN")


@pytest.fixture
def probe(tmp_path):
    p = RustDOSProbe(sys.executable, tmp_path, deterministic=True)
    p._json_request = Mock(return_value=OFFER)
    return p


@pytest.mark.parametrize("change", [{}, {"instance": None}, {"instance": "fedcba9876543210"}])
def test_every_status_after_negotiation_must_belong_to_the_same_server(probe, change):
    probe.negotiate_native(timeout=1)
    matching = dict(instance=OFFER["instance"], state_seq=1, paused=True)
    probe._json_request.side_effect = [matching, dict(state_seq=1, paused=True, **change)]
    assert probe.status() == matching
    with pytest.raises(RustDOSProbeError, match="instance"):
        probe.status(timeout=0.5)
    assert probe._json_request.call_count == 3
    probe._json_request.assert_called_with("GET", "/api/status", timeout=0.5)


def test_status_before_negotiation_does_not_require_extension_fields(probe):
    probe._json_request.return_value = {"paused": True}
    assert probe.status() == {"paused": True}
    probe._json_request.assert_called_once_with("GET", "/api/status", timeout=10.0)


@pytest.mark.parametrize("change", [
    dict(name="other"), dict(api_version=True), dict(api_version=2), dict(instance=None),
    dict(instance="0123456789abcdeg"), dict(instance="123"), dict(features="next_draw"),
    dict(features=["ops", "next_draw"]), dict(features=["if_state_seq", "next_draw"]),
    dict(features=BASE + ["next_draw", 0]), dict(features=BASE + ["next_draw", ""]),
    dict(features=BASE), dict(features=BASE + ["step_fetch_mov_imm_v1"]),
    dict(features=BASE + ["step_fetch_integer_v1"]), dict(features=BASE + ["step_fetch_store_v1"]),
    dict(features=BASE + ["step_fetch_alu_imm_v1"]), dict(features=BASE + ["run_data_far16_v1"]),
    dict(features=BASE + ["next_render_v1"]),
    dict(features=BASE + ["step_fetch_reg_v1"]), dict(features=BASE + ["run_data_index32_v1"]),
    dict(features=BASE + ["kbc_delivery_v1"]),
])
def test_failed_negotiation_discards_previous_offer(probe, change):
    assert probe.negotiate_native(timeout=1) == frozenset(FEATURES)
    assert probe.native_instance == OFFER["instance"]
    probe._json_request.assert_called_once_with("GET", "/api/version", timeout=1)
    probe._json_request.return_value = dict(OFFER, **change)
    with pytest.raises(RustDOSProbeError):
        probe.negotiate_native(timeout=1)
    assert not probe.native_features and probe.native_instance is None
    with pytest.raises(RustDOSProbeError, match="not negotiated"):
        probe.native_control("next_draw", {"until_ms": 10}, if_state_seq=3, timeout=1)
    assert probe._json_request.call_count == 2


@pytest.mark.parametrize("action,feature", [
    ("next_draw", "next_draw"), ("fast_resume", "deterministic_fast_resume"),
    ("run_data", "run_data_range_v1"),
    ("step_fetch", "step_fetch_accumulator_v1"), ("step_data", "step_data_moffs_v1"),
])
def test_partial_offer_dispatches_only_the_negotiated_route(probe, action, feature):
    probe._json_request.return_value = dict(OFFER, features=BASE + [feature])
    assert probe.negotiate_native(timeout=1) == {feature}
    body = {"until_ms": 12} if action in ("next_draw", "fast_resume") else {"stop_seq": 1}
    probe._json_request = Mock(return_value={"op": 3})
    for other in {"step_fetch", "step_data", "next_draw", "fast_resume", "run_data", "resume", None} - {action}:
        with pytest.raises(RustDOSProbeError, match="not negotiated"):
            probe.native_control(other, body, if_state_seq=2, timeout=1)
    assert probe.native_control(action, body, if_state_seq=2, timeout=1) == {"op": 3}
    probe._json_request.assert_called_once_with("POST", "/api/control/" + action, body,
                                                if_state_seq=2, timeout=1, accept=(200, 202))


@pytest.mark.parametrize("action", ["next_draw", "fast_resume"])
def test_resume_refuses_invalid_guard_or_deadline_before_dispatch(probe, action):
    probe.negotiate_native(timeout=1)
    probe._json_request.reset_mock()
    for guard in [None, False, -1, 1.0, 2**64]:
        with pytest.raises(RustDOSProbeError):
            probe.native_control(action, {"until_ms": 10}, if_state_seq=guard, timeout=1)
    for body in [None, {}, {"until_ms": True}, {"until_ms": 0}, {"until_ms": 2**64}, {"until_ms": 1, "wait": True}]:
        with pytest.raises(RustDOSProbeError):
            probe.native_control(action, body, if_state_seq=1, timeout=1)
    probe.deterministic = False
    with pytest.raises(RustDOSProbeError):
        probe.native_control(action, {"until_ms": 10}, if_state_seq=1, timeout=1)
    probe._json_request.assert_not_called()


def test_lost_native_reply_does_not_reconnect_or_reissue(probe, monkeypatch):
    probe.negotiate_native(timeout=1)
    del probe._json_request
    probe._port = 4321
    probe.process = SimpleNamespace(poll=lambda: None)
    connection = Mock()
    connection.getresponse.side_effect = ConnectionResetError("reply lost")
    factory = Mock(return_value=connection)
    monkeypatch.setattr("fdisbull.rust_dos_probe.HTTPConnection", factory)
    with pytest.raises(RustDOSProbeError, match="reply lost"):
        probe.native_control("next_draw", {"until_ms": 42}, if_state_seq=77, timeout=2)
    factory.assert_called_once()
    connection.request.assert_called_once_with("POST", "/api/control/next_draw", body=b'{"until_ms":42}',
                                               headers={"If-State-Seq": "77", "content-type": "application/json"})
    connection.close.assert_called_once()


@pytest.mark.parametrize("enabled,deterministic", [(False, True), (True, False), (True, True)])
def test_native_capabilities_follow_launch_mode(enabled, deterministic):
    d = object.__new__(RustDOSSession)
    d.native_extensions, d.deterministic, d.real_mode = enabled, deterministic, False
    d._native_features = frozenset(FEATURES if enabled else ())
    d._viewer = None
    d.probe = SimpleNamespace(capabilities={"input": {}, "timing": {"guest_clock": True}})
    caps = d._capabilities()
    assert caps["native_extensions"] is enabled
    assert caps["native_features"] == sorted(d._native_features)
    assert caps["native_next_draw"] is (enabled and deterministic)
    assert caps["native_next_retrace"] is (enabled and deterministic)
    assert caps["native_next_render"] is (enabled and deterministic)
    assert ("render" in caps["draw_sampling"]) is (enabled and deterministic)
    assert caps["native_frame_tap"] is (enabled and deterministic)
    assert caps["keyboard_delivery_checkpoint"] is enabled
    assert caps["fast_forward_scope"]["native_toggle"] is (enabled and deterministic)
    assert caps["code_layers"]["native_fetch_overlay"] is enabled
    assert caps["instruction_breakpoints"]["native_data_moffs"] is enabled
    assert ("native" in caps["instruction_breakpoints"]["views"]) is enabled
    assert bool(caps["instruction_breakpoints"]["native_range"]) is enabled
    if enabled:
        assert caps["instruction_breakpoints"]["native_range"]["max_ranges"] == 32
        assert caps["instruction_breakpoints"]["native_range"]["scalar_address_bits"] == [16, 32]
        assert "retf" in caps["instruction_breakpoints"]["native_range"]["far16"]
        assert caps["instruction_breakpoints"]["native_range"]["string_index_bits"] == [16, 32]
        assert caps["instruction_breakpoints"]["native_range"]["indexed_rep_restart"] is True
        assert caps["instruction_breakpoints"]["layered"]["register_direct"] == ["mov", "add", "sub", "cmp"]
        assert caps["instruction_breakpoints"]["layered"]["accumulator_immediate"] == ["add", "sub", "cmp"]
    assert caps["instruction_breakpoints"]["rep_element"]["native_restart"] is enabled
    assert caps["trace_views"]["layered"]["native_fetch_overlay"] is enabled


def test_cli_launch_forwards_opt_in_only_when_requested(monkeypatch):
    serve = Mock(return_value=0)
    monkeypatch.setattr(cli, "serve", serve)
    args = ["debug", "test.fdb", "--backend", "rust-dos", "--executable", "emulator", "--game-dir", "game"]
    assert cli.main(args) == 0
    assert "native_extensions" not in serve.call_args.args[1]
    assert cli.main([*args, "--native-extensions", "--deterministic"]) == 0
    project, params = serve.call_args.args
    assert project == "test.fdb" and params["native_extensions"] is True and params["deterministic"] is True


@pytest.mark.parametrize("backend,enabled", [("dosbox", True), ("rust-dos", 1), ("rust-dos", "true")])
def test_json_launch_rejects_mistyped_or_unrelated_opt_in(tmp_path, backend, enabled):
    binary = source(tmp_path)
    database = tmp_path / "test.fdb"
    with Project.create(database, binary, image="com"):
        pass
    workspace = DebugWorkspace()
    try:
        params = dict(backend=backend, executable="unused", game_dir=str(binary.parent), native_extensions=enabled)
        answer = cli.respond(dict(method="debug-launch", params=params), str(database), workspace)
        assert not answer["ok"] and "native_extensions" in str(answer["error"])
        assert not workspace.sessions
    finally:
        workspace.close()


def test_legacy_checkpoint_defaults_to_stock_and_rejects_non_boolean_flag():
    row = dict(id="test", version=1, sha256="test")
    data = b"RDOSSTAT\x01\x00" + (2).to_bytes(4, "little") + b"{}" + bytes(4) + b"payload"
    meta = dict(backend="rust-dos", runtime_profile="rust-dos-debug-v1")
    assert state_info(row, data, meta)["native_extensions"] is False
    with pytest.raises(ValueError, match="profile"):
        state_info(row, data, dict(meta, native_extensions=1))


def test_instance_change_during_launch_closes_without_registering_run(tmp_path, monkeypatch, probe):
    binary = source(tmp_path)
    probe.start = Mock()
    probe.wait_ready = Mock()
    probe.start_program = Mock(return_value={"instance": "0000000000000000"})
    probe.close = Mock()
    monkeypatch.setattr("fdisbull.rust_dos_backend.RustDOSProbe", Mock(return_value=probe))
    with Project.create(tmp_path / "instance.fdb", binary, image="com") as project:
        with pytest.raises(RustDOSProbeError, match="instance changed"):
            project.debugger(sys.executable, binary.parent, backend="rust-dos", deterministic=True,
                             native_extensions=True)
        probe.start_program.assert_called_once()
        probe.close.assert_called_once()
        assert not project.db.execute("SELECT 1 FROM debug_runs").fetchone()


@pytest.mark.skipif(not STOCK, reason="requires stock RUST_DOS_BIN")
def test_stock_opt_in_denied_before_program_launch(tmp_path, monkeypatch):
    binary = source(tmp_path)
    launch = Mock(side_effect=AssertionError("program ran before negotiation"))
    monkeypatch.setattr(RustDOSProbe, "start_program", launch)
    with Project.create(tmp_path / "stock.fdb", binary, image="com") as project:
        with pytest.raises(RustDOSProbeError, match="no supported native extensions"):
            project.debugger(STOCK, binary.parent, backend="rust-dos", deterministic=True, native_extensions=True)
        launch.assert_not_called()
        assert not project.db.execute("SELECT 1 FROM debug_runs").fetchone()


@pytest.mark.parametrize("enabled", [False, True])
def test_json_opt_in_and_checkpoint_fork_after_reopen(tmp_path, enabled, monkeypatch):
    executable = FORK if enabled else STOCK
    if not executable:
        pytest.skip("requires FDISBULL_NATIVE_RUST_DOS_BIN" if enabled else "requires RUST_DOS_BIN")
    if not enabled:
        monkeypatch.setattr(RustDOSProbe, "negotiate_native", Mock(side_effect=AssertionError("unexpected opt-in")))
    binary = source(tmp_path)
    db = tmp_path / "fork.fdb"
    with Project.create(db, binary, image="com"):
        pass
    workspace = DebugWorkspace()

    def call(method, **params):
        request = json.loads(json.dumps(dict(id=method, method=method, params=params)))
        response = cli.respond(request, str(db), workspace)
        assert response["ok"], response.get("error")
        return response["result"]

    options = dict(backend="rust-dos", deterministic=True)
    try:
        launch = call("debug-launch", **options, native_extensions=enabled, executable=executable, game_dir=str(binary.parent))
        caps = launch["capabilities"]
        assert caps["native_extensions"] is enabled and caps["native_next_draw"] is enabled
        if enabled:
            assert set(FEATURES).issubset(caps["native_features"])
        else:
            assert caps["native_features"] == []
        call("debug-step", run=launch["run"])
        parent = call("debug-save-state", run=launch["run"])
        assert call("debug-stop", run=launch["run"])["process_reaped"]
    finally:
        workspace.close()
    with Project(db) as project:
        assert project.debug_state_info(parent["artifact"])["native_extensions"] is enabled
        if enabled:
            with project.debugger(executable, binary.parent, **options) as stock_mode:
                assert not stock_mode.status()["capabilities"]["native_extensions"]
                with pytest.raises(ValueError, match="native_extensions"):
                    stock_mode.load_state(parent["artifact"])
                assert stock_mode.registers()["ip"] == "0100"
        child = project.debug_fork_state(parent["artifact"], executable, binary.parent,
                                         registers={"ax": {"expected": "1234", "value": "ABCD"}})
        assert project.debug_state_info(child["artifact"])["native_extensions"] is enabled
        with project.debugger(executable, binary.parent, **options, native_extensions=enabled) as restored:
            restored.load_state(child["artifact"])
            assert restored.registers()["ax"].upper() == "ABCD"
            assert restored.status()["capabilities"]["native_next_draw"] is enabled


def test_integer_fetch_is_independent_of_wide_immediates(probe):
    names = ["step_fetch_accumulator_v1", "step_fetch_integer_v1"]
    probe._json_request.return_value = dict(OFFER, features=BASE + names)
    assert probe.negotiate_native(timeout=1) == set(names)


def test_guarded_store_does_not_require_original_mov_observation(probe):
    names = ["step_fetch_accumulator_v1", "step_fetch_store_v1"]
    probe._json_request.return_value = dict(OFFER, features=BASE + names)
    assert probe.negotiate_native(timeout=1) == set(names)
