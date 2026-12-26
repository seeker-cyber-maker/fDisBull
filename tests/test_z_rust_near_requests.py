"""Check Rust-DOS public Z admission before an earlier action or a queue claim."""

from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from fdisbull.rust_dos_backend import RustDOSSession
from fdisbull.z_capture import save_recipe, validate_recipe
from fdisbull.z_controller import ZController
from test_z_controller import FakeProject, SOURCE


FEATURE = "near_frame_v1"
NEAR = {"invoke-native", "capture-native-call", "invoke-captured-call", "native-capture-watch"}
CAPTURE = dict(name="sample", code_selector=8, callsite=0x100000)
READ = dict(verb="call", params=dict(method="session.status"))


class Offline(RustDOSSession):
    def __init__(self):
        self.run_id = "test-owner"
        self.closed = False
        self.deterministic = True
        self.metadata = {"capabilities": {"breakpoints": True}}
        self.native_extensions = True
        self._native_features = (FEATURE,)
        self.probe = SimpleNamespace(native_instance="0123456789abcdef", native_features=(FEATURE,),
                                     _request_deadline=None, request_budget=nullcontext)
        self.calls = []

    def unexpected(self, *args, **kwargs):
        self.calls.append("unexpected")
        raise RuntimeError("Unexpected guest access during preflight")

    call = run = screenshot = _raw_status = unexpected

    def status(self):
        self.calls.append("status")
        return {"opaque": {"value": 42}}

    def registers(self):
        self.calls.append("registers")
        return {"ip": "0012"}

    def memory(self, address, *, length):
        self.calls.append((address, length))
        return {"data_base64": "AAE="}

    def close(self):
        self.closed = True


@pytest.fixture
def owner(tmp_path):
    actions = tmp_path / "actions.py"
    actions.write_text(SOURCE)
    with ZController(FakeProject(), Offline(), actions) as controller:
        yield controller


def test_public_listing_and_watch_status_are_inert(owner):
    listing = owner.handle({"verb": "list"})["result"]
    schemas = listing["builtin_parameters"]
    assert NEAR <= listing["builtins"].keys()
    assert all(schemas[k]["requires"]["feature"] == FEATURE for k in NEAR)
    assert schemas["call"]["read_only"] is True
    assert set(schemas["call"]["methods"]) == {"session.status", "state.get_registers", "memory.read"}
    assert set(schemas["capture-native-call"]["required"]) == set(CAPTURE)
    assert schemas["native-capture-watch"]["operations"] == ["arm", "status", "finish", "cancel"]
    assert owner.handle(dict(verb="native-capture-watch"))["result"]["phase"] == "absent"
    assert not owner.ctx.d.calls


@pytest.mark.parametrize("missing", ["configuration", "feature", "probe", "instance"])
def test_missing_negotiation_keeps_only_diagnostics(owner, missing):
    session = owner.ctx.d
    if missing == "configuration":
        session.native_extensions = False
    elif missing == "feature":
        session._native_features = ()
    elif missing == "probe":
        session.probe.native_features = ()
    else:
        session.probe.native_instance = None
    listing = owner.handle({"verb": "list"})["result"]
    assert NEAR <= set(listing["unavailable_builtins"])
    assert NEAR.isdisjoint(listing["builtin_parameters"])
    assert "call" in listing["builtins"]
    assert not owner.handle(dict(verb="capture-native-call", params=CAPTURE))["ok"]
    assert not session.calls


def test_closed_session_cannot_dispatch(owner):
    owner.ctx.d.closed = True
    for request in (READ, dict(verb="native-capture-watch"), dict(verb="capture-native-call", params=CAPTURE)):
        assert not owner.handle(request)["ok"]
    assert not owner.ctx.d.calls


def test_read_only_dispatch_and_queued_saved_read(owner):
    assert owner.handle(READ)["result"] == {"opaque": {"value": 42}}
    assert owner.ctx.call("state.get_registers") == {"ip": "0012"}
    read = dict(verb="call", params=dict(method="memory.read", params=dict(
        address=dict(space="linear", offset="0x1234"), length=2, view="ram")))
    assert owner.handle(read)["result"] == {"data_base64": "AAE="}
    assert owner.handle(dict(verb="capture-action", params=dict(name="inspect", steps=[read])))["ok"]
    owner.ctx.work_queue("add", id="pending", operation=dict(verb="inspect"))
    assert owner.handle(dict(verb="run-work"))["ok"]
    address = (dict(space="linear", offset=0x1234), 2)
    assert owner.ctx.d.calls == ["status", "registers", address, address]


def capture(**options):
    return dict(verb="capture-native-call", params={**CAPTURE, **options})


BAD = {
    "dosbox-only": dict(verb="call", params=dict(method="breakpoints.create", params={"once": True})),
    "bad-param-type": dict(verb="call", params=dict(method="state.get_registers", params=[])),
    "wrong-owner": dict(verb="call", params=dict(method="session.status", params={"session_id": "old"})),
    "bad-read": dict(verb="call", params=dict(method="memory.read", params=dict(
        address=dict(space="physical", offset=0xffffffff), length=2))),
    "stale-name": dict(verb="invoke-captured-call", params=dict(name="missing")),
    "name-conflict": dict(verb="invoke-captured-call", params=dict(name="sample", contract={"name": "other"})),
    "bad-replay": dict(verb="invoke-captured-call", params=dict(name="sample", timeout_ms=True)),
    "late-register": capture(argument_registers=["eax", "ebx", "EAX"]),
    "late-summary": capture(summary=1),
    "late-steps": capture(execute=False, continuation_steps=1),
    "late-watch": dict(verb="native-capture-watch", params=dict(
        op="arm", name="test", callsites=[0x100000, 0x100010], code_selector=8, qualification_guest_ms=-1)),
    "invoke-conflict": dict(verb="invoke-native", params=dict(entry=0x1200, boundary=0x1300, code_selector=8,
                                                           expected_hex="90" * 8, directory="A", args={"eax": 1})),
    "recursive-trigger": capture(trigger=capture()),
    "unsupported-trigger": capture(trigger=dict(verb="call", params=dict(method="memory.write"))),
    "unknown-trigger": capture(trigger=dict(verb="retired-action")),
    "bad-action-params": capture(trigger=dict(verb="step", params=dict(obsolete=True))),
    "bad-run-trigger": capture(trigger=dict(verb="run", params=dict(guest_ms=False))),
}


@pytest.mark.parametrize("case", BAD)
def test_invalid_request_preserves_prior_steps_and_pending_task(owner, tmp_path, case):
    bad = BAD[case]
    for name, steps in (("saved", [bad]), ("outer", [READ, dict(verb="saved")])):
        save_recipe(owner.recipes_path, name, validate_recipe(name, steps))
    owner.ctx.work_queue("add", id="pending", operation=bad)
    queue = tmp_path / "work.z.json"
    original = queue.read_bytes()
    saved = owner.recipes_path.read_bytes()
    for request in (bad, dict(verb="outer"),
                    dict(verb="capture-action", params=dict(name="new", steps=[READ, bad], execute=True))):
        reply = owner.handle(request)
        assert not reply["ok"], reply
        assert not owner.ctx.d.calls, (request, owner.ctx.d.calls, reply)
        assert queue.read_bytes() == original, (request, reply)
        assert owner.recipes_path.read_bytes() == saved
        assert not (tmp_path / "evidence").exists()


def test_capture_then_replay_can_be_planned_without_an_existing_frame(owner):
    steps = [capture(), dict(verb="invoke-captured-call", params=dict(name="sample"))]
    result = owner.handle(dict(verb="capture-action", params=dict(name="future", steps=steps)))
    assert result["ok"], result
    listing = owner.handle({"verb": "list"})["result"]
    assert "future" in {action["name"] for action in listing["actions"]}
    assert not owner.ctx.d.calls


@pytest.mark.parametrize("case", BAD)
def test_known_invalid_queue_operation_is_never_claimed(owner, tmp_path, case):
    owner.ctx.work_queue("add", id="pending", operation=BAD[case])
    queue = tmp_path / "work.z.json"
    original = queue.read_bytes()
    for params in ({}, {"id": "pending"}):
        reply = owner.handle(dict(verb="run-work", params=params))
        assert not reply["ok"], reply
        assert queue.read_bytes() == original, (reply, queue.read_text())
        assert not owner.ctx.d.calls
        assert not (tmp_path / "evidence").exists()


def test_nested_trigger_cannot_hide_dosbox_operation(owner):
    save_recipe(owner.recipes_path, "legacy", validate_recipe("legacy", [BAD["dosbox-only"]]))
    request = capture(trigger=dict(verb="legacy"))
    save_recipe(owner.recipes_path, "wrapper", validate_recipe("wrapper", [READ, request]))
    assert not owner.handle(request)["ok"]
    assert not owner.handle(dict(verb="wrapper"))["ok"]
    assert not owner.ctx.d.calls


def test_queued_capture_then_replay_plan_validated_in_order(owner):
    steps = [capture(), dict(verb="invoke-captured-call", params=dict(name="sample"))]
    save_recipe(owner.recipes_path, "plan", validate_recipe("plan", steps))
    owner.ctx.work_queue("add", id="pending", operation=dict(verb="plan"))
    listing = owner.handle(dict(verb="list"))["result"]
    assert "plan" in {action["name"] for action in listing["actions"]}
    assert not owner.ctx.d.calls


def _reject_before_read_or_claim(owner, tmp_path, operation):
    save_recipe(owner.recipes_path, "route52", validate_recipe("route52", [READ, operation]))
    owner.ctx.work_queue("add", id="pending", operation=operation)
    queue = tmp_path / "work.z.json"
    original = queue.read_bytes()
    for request in (dict(verb="route52"), dict(verb="run-work", params=dict(id="pending"))):
        reply = owner.handle(request)
        assert not reply["ok"], reply
        assert not owner.ctx.d.calls
        assert queue.read_bytes() == original
        assert not (tmp_path / "evidence").exists()


def test_fixed_recipe_trigger_rejects_extra_arguments_before_capture(owner, tmp_path):
    save_recipe(owner.recipes_path, "fixed", validate_recipe("fixed", [READ]))
    operation = capture(trigger=dict(verb="fixed", params=dict(amount=2)))
    assert not owner.handle(operation)["ok"]
    _reject_before_read_or_claim(owner, tmp_path, operation)
    assert "native_capture_pending" not in owner.ctx.state


def test_fixed_recipe_trigger_accepts_empty_arguments(owner):
    save_recipe(owner.recipes_path, "fixed", validate_recipe("fixed", [READ]))
    step = capture(trigger=dict(verb="fixed", params={}))
    reply = owner.handle(dict(verb="capture-action", params=dict(name="valid", steps=[step])))
    assert reply["ok"], reply
    assert not owner.ctx.d.calls


def _retained(ctx, arguments):
    from fdisbull.z_call_contract import _identity
    from fdisbull.z_rust_near import _frozen

    record = dict(format="fdisbull-native-call-contract-1", backend="rust-dos", name="sample",
                  status="returned", returned_stack_matches=True, returned_segments_match=True,
                  entry_conditions=dict(stack=dict(address=0x2000, bytes=32)),
                  return_address_matches=True, runtime=_identity(ctx), continuation=[], arguments=arguments)
    ctx.d._z_observed = {"sample": _frozen(record)}
    ctx.state["native_call_contracts"] = {"sample": record}


@pytest.mark.parametrize("arguments", [
    [],
    [dict(register="EAX", pointer_hypothesis=None)],
    [dict(register="EAX", pointer_hypothesis=dict(hex="4142"))],
    [dict(register="EAX", pointer_hypothesis=dict(c_string="A", c_string_bytes=2))],
])
def test_unavailable_or_too_short_string_rejected_before_read_or_claim(owner, tmp_path, arguments):
    _retained(owner.ctx, arguments)
    operation = dict(verb="invoke-captured-call", params=dict(name="sample", string_args={"EaX": "AB"}))
    _reject_before_read_or_claim(owner, tmp_path, operation)


def test_string_capacity_includes_terminator(owner):
    from fdisbull.z_rust_requests import Plan

    _retained(owner.ctx, [dict(register="EAX", pointer_hypothesis=dict(address=0x1800, c_string="AB", c_string_bytes=3))])
    Plan(owner.ctx).admit("invoke-captured-call", dict(name="sample", string_args={"eAx": "CD"}))
    assert not owner.ctx.d.calls


def test_planned_string_capacity_and_register_selection(owner):
    from fdisbull.z_rust_requests import Plan

    plan = Plan(owner.ctx)
    plan.admit("capture-native-call", dict(CAPTURE, argument_registers=["eax"], argument_bytes=3))
    for strings in ({"EBX": "A"}, {"EAX": "ABC"}):
        with pytest.raises(ValueError):
            plan.admit("invoke-captured-call", dict(name="sample", string_args=strings))
    plan.admit("invoke-captured-call", dict(name="sample", string_args={"EAX": "AB"}))
    assert not owner.ctx.d.calls


@pytest.mark.parametrize("phase", ["cleanup_failed", "finish_failed"])
@pytest.mark.parametrize("op", ["arm", "finish"])
def test_failed_watch_blocks_rearm_and_finish_before_read_or_claim(owner, tmp_path, phase, op):
    owner.ctx.state["native_capture_watch"] = dict(phase=phase, name="sample", breakpoints=[])
    params = dict(op=op)
    if op == "arm":
        params.update(name="second", callsites=[CAPTURE["callsite"]], code_selector=8)
    _reject_before_read_or_claim(owner, tmp_path, dict(verb="native-capture-watch", params=params))


@pytest.mark.parametrize("phase", ["armed", "cleanup_failed", "finish_failed"])
@pytest.mark.parametrize("queued", [False, True])
def test_explicit_cancel_available_for_active_watch(owner, phase, queued):
    from fdisbull.z_call_contract import _identity

    # No point remains to delete. The existing cleanup code still owns any
    # unresolved records and must never retry an ambiguous deletion.
    state = dict(phase=phase, name="sample", breakpoints=[], runtime=_identity(owner.ctx))
    owner.ctx.state["native_capture_watch"] = state
    operation = dict(verb="native-capture-watch", params=dict(op="cancel"))
    if queued:
        owner.ctx.work_queue("add", id="cancel-watch", operation=operation)
        request = dict(verb="run-work")
    else:
        save_recipe(owner.recipes_path, "cancel-watch", validate_recipe("cancel-watch", [operation]))
        request = dict(verb="cancel-watch")
    reply = owner.handle(request)
    assert reply["ok"], reply
    assert state["phase"] == "cancelled"
    assert not owner.ctx.d.calls


@pytest.mark.parametrize("key", ["native_call_pending", "native_contract_pending"])
def test_interrupted_caller_blocks_a_later_save_before_first_step(owner, tmp_path, key):
    owner.ctx.state[key] = {"phase": "checking_return"}
    recipe = [READ, dict(verb="session-save", params=dict(slot="borrowed"))]
    result = owner.handle(dict(verb="capture-action", params=dict(
        name="unsafe", steps=recipe, execute=True)))
    assert not result["ok"] and not owner.ctx.d.calls
    assert not owner.ctx._session_slots


def test_watch_publication_checks_the_effective_finish_path(owner, tmp_path):
    from fdisbull.z_rust_requests import Plan

    plan = Plan(owner.ctx)
    first = dict(op="arm", name="first", callsites=[0x1200], code_selector=8, output="hit.json")
    plan.admit("native-capture-watch", first)
    plan.admit("native-capture-watch", dict(op="cancel"))
    plan.admit("native-capture-watch", first)
    plan.admit("native-capture-watch", dict(op="finish", output="hit.json", summary=False))
    plan.admit("native-capture-watch", dict(first, name="second"))
    with pytest.raises(ValueError, match="different output files"):
        plan.admit("native-capture-watch", dict(op="finish"))
    assert not owner.ctx.d.calls
    assert not (tmp_path / "hit.json").exists()


@pytest.mark.parametrize("key", ["native_contract", "native_contract_partial", "native_replay"])
def test_final_report_preserves_a_file_created_since_preflight(owner, tmp_path, key):
    from fdisbull.z_rust_requests import validate

    destination = tmp_path / "out.json"
    validate("capture-native-call", dict(CAPTURE, output=destination.name), tmp_path)
    destination.write_text("another observer")
    with pytest.raises(FileExistsError):
        owner.ctx._retain_analysis(key, {"observed": 1}, destination.name)
    assert owner.ctx.state[key] == {"observed": 1}
    assert destination.read_text() == "another observer"
    assert not owner.ctx.d.calls


def test_invalid_evidence_parents_block_an_earlier_action(owner, tmp_path):
    (tmp_path / "file").write_text("original")
    (tmp_path / "link.json").symlink_to("missing")
    for output in ("file/child.json", "link.json"):
        operation = dict(verb="native-capture-watch", params=dict(
            op="arm", name="watch", callsites=[0x1200], code_selector=8, output=output))
        reply = owner.handle(dict(verb="capture-action", params=dict(
            name="future", steps=[READ, operation], execute=True)))
        assert not reply["ok"] and not owner.ctx.d.calls
    assert (tmp_path / "file").read_text() == "original"
    assert not (tmp_path / "missing").exists()


def _arm_sample(**options):
    return dict(op="arm", name="sample", callsites=[CAPTURE["callsite"]], code_selector=8, **options)


@pytest.mark.parametrize("planned", [False, True])
def test_duplicate_watch_name_rejected_before_earlier_read_or_claim(owner, tmp_path, planned):
    arm = dict(verb="native-capture-watch", params=_arm_sample())
    if planned:
        save_recipe(owner.recipes_path, "duplicate", validate_recipe("duplicate", [capture(), arm]))
        operation = dict(verb="duplicate")
    else:
        _retained(owner.ctx, [])
        operation = arm
    _reject_before_read_or_claim(owner, tmp_path, operation)


def test_cancelled_replacement_preserves_old_name_until_restore(owner):
    from fdisbull.z_rust_requests import Plan

    _retained(owner.ctx, [])
    plan = Plan(owner.ctx)
    watch = "native-capture-watch"
    plan.admit(watch, _arm_sample(replace=True))
    plan.admit(watch, dict(op="cancel"))
    with pytest.raises(ValueError, match="already captured"):
        plan.admit(watch, _arm_sample())
    plan.admit("session-restore", dict(slot="earlier"))
    plan.admit(watch, _arm_sample())
    plan.admit(watch, dict(op="cancel"))
    plan.admit("capture-native-call", CAPTURE)
    plan.admit(watch, _arm_sample(replace=True))
    plan.admit(watch, dict(op="finish"))
    with pytest.raises(ValueError, match="already captured"):
        plan.admit(watch, _arm_sample())
    assert not owner.ctx.d.calls


@pytest.mark.parametrize("phase", ["cleanup_failed", "finish_failed"])
def test_unresolved_watch_still_blocks_planned_restore(owner, phase):
    from fdisbull.z_rust_requests import Plan

    owner.ctx.state["native_capture_watch"] = dict(phase=phase, name="sample")
    with pytest.raises(ValueError, match="Cancel the watch"):
        Plan(owner.ctx).admit("session-restore", dict(slot="earlier"))
    assert not owner.ctx.d.calls


def _string(register, address):
    return dict(register=register, pointer_hypothesis=dict(address=address, c_string="ABCDE", c_string_bytes=6))


@pytest.mark.parametrize("addresses,strings", [
    ((0x1800, 0x1805), {"eax": "ABCDE", "ebx": ""}),  # The recorded NUL overlaps.
    ((0x1800, 0x1804), {"EBX": "X", "EAX": "A"}),  # Only the preserved suffix overlaps.
    ((0x1ffb, 0x1800), {"eax": "A"}),  # Shorter override still reaches the stack.
    ((0x201f, 0x1800), {"eax": ""}),  # Empty replacement at the last stack byte.
])
def test_overlapping_string_writes_block_saved_and_queued_replay(owner, tmp_path, addresses, strings):
    from fdisbull.z_rust_requests import Plan

    _retained(owner.ctx, [_string("EAX", addresses[0]), _string("EBX", addresses[1])])
    params = dict(name="sample", string_args=strings)
    with pytest.raises(ValueError, match="regions overlap"):
        Plan(owner.ctx).admit("invoke-captured-call", params)
    _reject_before_read_or_claim(owner, tmp_path, dict(verb="invoke-captured-call", params=params))


def test_adjacent_recorded_windows_are_disjoint(owner):
    from fdisbull.z_rust_requests import Plan

    _retained(owner.ctx, [_string("EAX", 0x1ff4), _string("EBX", 0x1ffa), _string("ECX", 0x2020)])
    Plan(owner.ctx).admit("invoke-captured-call",
                          dict(name="sample", string_args={"eax": "A", "EBX": "B", "ecx": ""}))
    assert not owner.ctx.d.calls
