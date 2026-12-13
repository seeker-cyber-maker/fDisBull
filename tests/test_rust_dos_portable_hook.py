"""The breakpoint that fired and the PC after a redirect are different facts."""
import os

import pytest

from fdisbull.debug_script import execute_script, validate_script
from fdisbull.debug_semantics import after_dos_hooks, normalize_stop
from fdisbull.project import Project


# 0100 MOV AX,1111h. Skip MOV AX,2222h at 0103 and stop before the
# store at 0106. One more instruction commits the original AX at 0140.
CODE = bytes.fromhex("b81111 b82222 a34001 b44c cd21").ljust(66, b"\0")
HOOK = dict(address="1000:0103", actions=[dict(op="redirect", address="1000:0106")])


@pytest.fixture(params=["dosbox", "rust-dos-v86", "rust-dos-real"])
def guest(tmp_path, request):
    rust = request.param != "dosbox"
    exe = os.environ.get("RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX")
    if not exe:
        pytest.skip("requires the selected DOS debugger")
    game = tmp_path / "game"
    game.mkdir()
    path = game / "HOOK.COM"
    path.write_bytes(CODE)
    with Project.create(tmp_path / "hook.fdb", path, image="com") as p:
        p.analyze()
        with p.debugger(exe, game, backend="rust-dos" if rust else "dosbox", deterministic=rust,
                        real_mode=request.param == "rust-dos-real") as d:
            yield d
    assert path.read_bytes() == CODE


def _linear(pc):
    assert pc["space"] == "segmented"
    return int(pc["segment"], 16) * 16 + int(pc["offset"], 16)


def _check_redirect(d, hook, result, regs):
    assert result["outcome"] == "hook"
    hit, = result["hook_hits"]
    assert hit["hook"] == hook["hook"] and hit["hit"] == 1
    trigger = hit["stop"]["stop_reason"]
    assert trigger["breakpoint_id"] == hook["breakpoints"][0]
    if "address" in trigger:
        assert _linear(trigger["address"]) == d.runtime_base + 3
    else:
        assert int(trigger["breakpoint_id"], 16) == d.runtime_base + 3
    action, = hit["actions"]
    assert action["op"] == "redirect" and int(action["result"]["runtime_linear"], 16) == d.runtime_base + 6
    assert regs["project_address"] == "0x10106" and int(regs["general"]["eax"], 16) & 0xffff == 0x1111
    live = int(regs["segments"]["cs"], 16) * 16 + int(regs["instruction_pointer"], 16)
    assert live == d.runtime_base + 6
    stop = result["stop"]
    assert stop["trigger"] == "breakpoint" and stop["instruction_completed"] is False
    assert _linear(stop["causing_instruction"]) == d.runtime_base + 3
    assert _linear(stop["resume_pc"]) == live
    assert stop["after_hooks_pc"] == stop["resume_pc"]
    assert not d.hooks()["hooks"]


def test_manual_redirect_reports_live_resume_pc(guest):
    hook = guest.hook(**HOOK)
    result = guest.run(stop_on_hook=True, timeout_ms=5000)
    assert guest.memory("1000:0140", length=2)["hex"] == "0000"
    _check_redirect(guest, hook, result, guest.registers())
    events = guest.project.debug_events(guest.run_id)["events"]
    last = [row["evidence"] for row in events if row["operation"] == "run"][-1]
    assert last["stop"] == result["stop"] and last["hook_hits"] == result["hook_hits"]


def test_resume_through_redirect_to_exit_has_no_target_pc(guest):
    hook = guest.hook(**HOOK)
    result = guest.run(timeout_ms=5000)
    assert result["outcome"] == "guest_exit"
    assert [h["hook"] for h in result["hook_hits"]] == [hook["hook"]]
    stop = result["stop"]
    assert stop["context"] == "dos-process" and stop["exit_code"] == 0x11
    assert stop["resume_pc"] is stop["after_hooks_pc"] is None


@pytest.mark.parametrize("guest", ["rust-dos-real", "rust-dos-v86"], indirect=True)
def test_counted_rust_step_preserves_trigger_before_redirect(guest):
    hook = guest.hook(**HOOK)
    result = guest.step(2)
    assert not result["completed"] and result["steps"] == 1
    _check_redirect(guest, hook, result, guest.registers())
    assert guest.memory("1000:0140", length=2)["hex"] == "0000"


def _script():
    return {"format": "fdisbull-script-1", "steps": [
        dict(op="hook", **HOOK),
        dict(op="run", stop_on_hook=True, expect="hook"),
        {"op": "registers", "as": "redirected"},
        {"op": "assert", "value": "$redirected.project_address", "equals": "0x10106"},
        {"op": "memory", "address": "1000:0140", "length": 2, "as": "pending"},
        {"op": "assert", "value": "$pending.hex", "equals": "0000"},
        {"op": "step"},
        {"op": "memory", "address": "1000:0140", "length": 2, "as": "stored"},
        {"op": "assert", "value": "$stored.hex", "equals": "1111"},
    ]}


def test_portable_script_inspects_redirect_before_continuing(guest):
    script = _script()
    saved = guest.project.debug_save_script("redirect.json", script)
    report = guest.script(script_id=saved["script_id"], timeout_ms=10000)
    assert report["ok"], report["error"]
    assert report["completed_steps"] == len(script["steps"])
    assert guest.registers()["project_address"] == "0x10109"
    hook, result, regs = [row["result"] for row in report["steps"][:3]]
    _check_redirect(guest, hook, result, regs)


@pytest.mark.parametrize("backend", [None, "rust-dos"])
@pytest.mark.parametrize("options", [{}, {"stop_on_hook": False}, {"stop_on_hook": 1}])
def test_reject_expect_hook_without_requesting_a_stop(backend, options):
    script = {"format": "fdisbull-script-1", "steps": [
        {"op": "run", "guest_ms": 30}, dict(op="run", expect="hook", **options)]}
    if backend:
        script["backend"] = backend
    with pytest.raises(ValueError, match="stop_on_hook"):
        validate_script(script)


def test_resolved_false_cannot_send_a_run_expecting_a_hook():
    class Session:
        backend_name = "dosbox"
        run_id = "offline"

        def _artifact(self, name, kind, data, metadata):
            return {"artifact": name}

        def run(self, *, timeout_ms=10000, stop_on_hook=False):
            pytest.fail("Must validate the resolved flag before dispatch")

    report = execute_script(Session(), {"format": "fdisbull-script-1", "steps": [
        {"op": "run", "expect": "hook", "stop_on_hook": "$hold"}]}, bindings={"hold": False})
    assert not report["ok"] and "stop_on_hook" in str(report["error"])


def test_missing_resume_readback_never_falls_back_to_the_trigger():
    address = dict(space="segmented", segment="0x1000", offset="0x103")
    native = dict(kind="breakpoint", address=address)
    for backend in ("dosbox", "dosbox-qemu"):
        result = normalize_stop(backend, native, outcome="hook")
        assert result["causing_instruction"] == address and result["resume_pc"] is None
        terminal = normalize_stop(backend, dict(kind="guest_exit", guest_exit={}), outcome="guest_exit")
        stop = after_dos_hooks(terminal, address)
        assert stop["after_hooks_pc"] is stop["resume_pc"] is None


@pytest.mark.parametrize(("backend", "outcome"), [
    ("dosbox", "guest_exit"), ("dosbox-qemu", "guest_tsr"), ("rust-dos", "program_exit"),
    ("rust-dos", "guest_exit"), ("rust-dos", "guest_tsr"),
])
def test_missing_exit_details_cannot_expose_the_parent_pc(backend, outcome):
    parent = dict(space="segmented", segment="0x1000", offset="0x20")
    for detail in ({}, {"guest_exit": False, "exit": "unknown"}):
        native = dict(detail, kind=outcome, address=parent)
        stop = normalize_stop(backend, native, outcome=outcome, stopped_pc=parent)
        assert stop["context"] == "dos-process" and stop["resume_pc"] is None
        final = after_dos_hooks(stop, parent)
        assert final["after_hooks_pc"] is final["resume_pc"] is None
        assert not set(final) & {"guest_exit", "program_exit", "exit_code", "exit_code_source"}
