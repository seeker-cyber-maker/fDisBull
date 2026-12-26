"""Offline discovery, dispatch and whole-plan checks for Rust-DOS queries."""

from types import SimpleNamespace

import pytest

from fdisbull.rust_dos_backend import RustDOSSession
from fdisbull.z_capture import save_recipe, validate_recipe
from fdisbull.z_controller import ZController
from fdisbull.z_rust_call import available_methods, call, check_call
from test_z_controller import FakeProject


BASE = ("session.status", "state.get_registers", "memory.read")
EXTRA = ("agent.capabilities", "input.keyboard.state")


class Offline(RustDOSSession):
    def __init__(self):
        self.run_id = "owned"
        self.closed = False
        self.deterministic = True
        self.metadata = dict(capabilities=dict(backend="rust-dos", native_features=["test"],
                                               input={"keyboard_held_leases": True}),
                             unrelated="private")
        self.probe = SimpleNamespace(status=self.query)
        self._keyboard_leases = {"key-1": "a"}
        self.reads = 0

    def query(self):
        self.reads += 1
        return {"input_queue": 2, "input": {"pending": True}}

    def close(self):
        self.closed = True


class Adapter:
    backend_name = "rust-dos"
    z_rust_call_methods = BASE
    closed = False
    run_id = "adapter"
    metadata = {"capabilities": {"backend": "rust-dos"}}

    def status(self):
        pytest.fail("Unrequested guest access")

    memory = registers = keyboard_state = status

    def close(self):
        self.closed = True


def owner(tmp_path, session):
    actions = tmp_path / "actions.py"
    actions.write_text("ACTIONS = {}")
    return ZController(FakeProject(), session, actions)


def request(method, params=None):
    return dict(verb="call", params=dict(method=method, params=params))


def methods(controller):
    return controller.handle(dict(verb="list"))["result"]["builtin_parameters"]["call"]["methods"]


def test_queries_have_distinct_read_costs_and_preserve_session(tmp_path):
    session = Offline()
    with owner(tmp_path, session) as controller:
        assert methods(controller) == list(BASE + EXTRA)
        result = controller.handle(request("agent.capabilities"))["result"]
        assert result == session.metadata["capabilities"]
        result["native_features"].clear()
        result["input"].clear()
        assert session.metadata["capabilities"]["native_features"] == ["test"]
        assert session.metadata["capabilities"]["input"] == {"keyboard_held_leases": True}
        assert session.reads == 0
        keyboard = controller.handle(request("input.keyboard.state", {}))["result"]
        assert keyboard == dict(run="owned", backend="rust-dos", pending_input_events=2,
                                input={"pending": True}, keyboard=dict(pending_events=2,
                                owned_keys=1, owned_leases=["key-1"]))
        assert session.reads == 1 and session._keyboard_leases == {"key-1": "a"}
    assert not available_methods(session)
    for method in EXTRA:
        with pytest.raises(ValueError, match="unavailable"):
            call(session, method)
    assert session.reads == 1


@pytest.mark.parametrize("method", EXTRA)
@pytest.mark.parametrize("params", [[], False, {"session_id": "another"}, {"timeout": 1}, {"path": "/"}])
def test_reject_extra_params_before_io(method, params):
    session = Offline()
    with pytest.raises(ValueError):
        check_call(method, params)
    with pytest.raises(ValueError):
        call(session, method, params)
    assert session.reads == 0


@pytest.mark.parametrize("method", ["breakpoints.list", "video.probe", "input.keyboard.press", "trace.enable"])
def test_no_incidental_operations(method):
    session = Offline()
    with pytest.raises(ValueError, match="Unsupported"):
        call(session, method)
    assert session.reads == 0


@pytest.mark.parametrize("method", EXTRA)
def test_adapter_cannot_acquire_new_queries_through_plans(tmp_path, method):
    with owner(tmp_path, Adapter()) as controller:
        assert methods(controller) == list(BASE)
        bad = request(method)
        save_recipe(controller.recipes_path, "old", validate_recipe("old", [request("session.status"), bad]))
        controller.ctx.work_queue("add", id="pending", operation=bad)
        path = tmp_path / "work.z.json"
        initial = path.read_bytes()
        for step in (bad, dict(verb="old"), dict(verb="run-work")):
            response = controller.handle(step)
            assert not response["ok"] and "unavailable" in response["error"]["message"]
            assert path.read_bytes() == initial


def test_keyboard_failure_is_not_retried_or_coerced():
    session = Offline()

    def timeout():
        session.reads += 1
        raise TimeoutError("lost reply")

    session.probe.status = timeout
    with pytest.raises(TimeoutError, match="lost reply"):
        call(session, "input.keyboard.state")
    assert session.reads == 1


def test_dosbox_capabilities_use_owned_launch_reply(tmp_path):
    from fdisbull.debugger import DebugSession

    class Owner(DebugSession):
        def __init__(self):
            self.rpc = SimpleNamespace(capabilities={"input": {"keyboard": True}})
            self.closed = False
            self.run_id = "reference"

        def call(self, *args, **kwargs):
            pytest.fail("The session would add a session_id to a connection-level query")

        def close(self):
            self.closed = True

    session = Owner()
    with owner(tmp_path, session) as controller:
        result = controller.handle(request("agent.capabilities"))
        assert result["ok"] and result["result"] == session.rpc.capabilities
        result["result"]["input"].clear()
        assert session.rpc.capabilities["input"]["keyboard"]
        assert not controller.handle(request("agent.capabilities", {"other": 1}))["ok"]
        session.close()
        assert not controller.handle(request("agent.capabilities"))["ok"]


def test_missing_reader_excluded():
    session = Offline()
    session.keyboard_state = None
    assert available_methods(session) == BASE + ("agent.capabilities",)
    with pytest.raises(ValueError, match="unavailable"):
        call(session, "input.keyboard.state")
    assert session.reads == 0


def test_native_queue_executes_only_the_requested_status_read(tmp_path):
    session = Offline()
    with owner(tmp_path, session) as controller:
        save_recipe(controller.recipes_path, "diagnose",
                    validate_recipe("diagnose", [request(method) for method in EXTRA]))
        controller.ctx.work_queue("add", id="check", operation=dict(verb="diagnose"))
        assert "diagnose" in {item["name"] for item in controller.handle(dict(verb="list"))["result"]["actions"]}
        assert session.reads == 0
        reply = controller.handle(dict(verb="run-work", params=dict(id="check")))
        assert reply["ok"], reply
        assert session.reads == 1


@pytest.mark.parametrize("case", ["busy", "changed", "occupied", "timeout", "success"])
def test_startup_retry_needs_an_explicit_pre_execution_refusal(case):
    from test_z_rust_near_live import _entry_checkpoint

    boot = dict(cpu_mode="real", instruction_pointer="0x100", flags="0x0202", general={}, segments={},
                session_id="expected", state_revision=1)
    current = dict(boot, state_revision=2) if case == "changed" else dict(boot)
    state = {"startup": 1} if case == "occupied" else {}
    history = []

    def send(request):
        history.append(request)
        if case == "success":
            return dict(ok=True, result={"slot": "startup"})
        error = dict(type="DebuggerError", message="VGA mode change is pending; checkpoint refused (STATE_FAILED)")
        if case == "timeout":
            error.update(type="TimeoutError", message="no reply")
        return dict(ok=False, error=error)

    debugger = SimpleNamespace(registers=lambda: current)
    z = SimpleNamespace(ctx=SimpleNamespace(d=debugger, _session_slots=state), handle=send)
    if case == "busy":
        assert _entry_checkpoint(z, boot) is None
    elif case == "success":
        assert _entry_checkpoint(z, boot) == {"slot": "startup"}
    else:
        with pytest.raises(AssertionError):
            _entry_checkpoint(z, boot)
    assert history == [{"verb": "session-save", "params": {"slot": "startup"}}]
