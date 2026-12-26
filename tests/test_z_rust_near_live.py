"""The same three homegrown DOS programs in independent, disposable owners."""

import base64
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from fdisbull.project import Project
from fdisbull.z_controller import ZController

# Use the same bytes on machines without an assembler. Rebuilding from
# the adjacent NASM sources checks the entire program including data.
PROGRAMS = {
    "tally": bytes.fromhex(
        "90fa6631db8ccb66c1e3046681c30001000067668d434066a3880167668d839800000066"
        "a39201660f011690010f20c00c010f22c066ff2e880100000000000066b810008ed88ec0"
        "8ed08da3001200008dbb00010000fcb80300000090909090eb4e90909090909090909090"
        "909090909090909090909090909090909090909090900000000000000000000008000000"
        "17000000000000000000000000000000ffff0000009bcf00ffff00000093cf00e81b0000"
        "0090e825000000b803000000eb9e909090909090909090909090909089470401078b07c3"
        "90909090909090908b57088957108b570c895714c3000000000000000000000000000000"
        "00000000000000000000000053544152532137"
    ).ljust(4864, b"\0"),
    "label": bytes.fromhex(
        "90fa6631db8ccb66c1e3046681c30001000067668d434066a3880167668d839800000066"
        "a39201660f011690010f20c00c010f22c066ff2e880100000000000066b810008ed88ec0"
        "8ed08da3001200008dbb00010000fcb80300000090909090eb4e90909090909090909090"
        "909090909090909090909090909090909090909090900000000000000000000008000000"
        "17000000000000000000000000000000ffff0000009bcf00ffff00000093cf008d832001"
        "0000e815000000b803000000eb9e909090909090909090909090909089c631c08a0c0684"
        "c9740a884c07044083f80f72efc6440704008907c3000000000000000000000000000000"
        "00000000ffffffff2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e534146450000000000000000"
        "484f4d45"
    ).ljust(4864, b"\0"),
    "orbit": bytes.fromhex(
        "90fae4920c0224fee6926631db8ccb66c1e3046681c30001000067668d436866a3400167"
        "668d435066a34a01660f011648010f20c00c010f22c066ff2e4001000000000008000000"
        "17000000000000000000000000000000ffff0000009bcf00ffff00000093cf0066b81000"
        "8ed88ec08ed0bc00002500fc8db300010000bf00002400a5a5a5a5a5a5a5a5a5a5a5a5a5"
        "a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5bb00002400bf800024"
        "00ba88002400b803000000ffe30000000000000000000000000000000000000000000000"
        "000000000000000000000000000000000000000000000000000000000000000000000000"
        "0000000090eb2d9090909090909090909090909090909090909090909090909090909090"
        "90909090909090909090909090909090e81b00000090e825000000b803000000ebbe9090"
        "90909090909090909090909089470401078b07c3909090909090909031c08a0c0284c974"
        "0a884c07104083f80772efc644071000c30000000000000000000000000000004f524249"
        "54"
    ).ljust(416, b"\0"),
}
VERBS = {"call", "invoke-native", "capture-native-call", "invoke-captured-call", "native-capture-watch"}


@pytest.mark.parametrize("name", PROGRAMS)
def test_reference_program_rebuild(tmp_path, name):
    nasm = shutil.which("nasm")
    if not nasm:
        pytest.skip("the optional assembly check requires NASM")
    source = Path(__file__).parent / "fixtures" / f"near_{name}.asm"
    target = tmp_path / (name + ".com")
    subprocess.run([nasm, "-f", "bin", source, "-o", target], check=True, timeout=30)
    assert target.read_bytes() == PROGRAMS[name]


@contextmanager
def _launched(folder, name, profile):
    rust = profile != "dosbox"
    executable = os.environ.get("FDISBULL_NATIVE_RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX")
    if not executable:
        pytest.skip("select a local DOS debugger")
    game = folder / "game"
    game.mkdir(parents=True)
    target = game / (name.upper() + ".COM")
    target.write_bytes(PROGRAMS[name])
    actions = folder / "actions.py"
    actions.write_text("ACTIONS = {}\n")
    db = folder / "program.fdb"
    with Project.create(db, target, image="com") as p:
        p.analyze()
    options = dict(backend="rust-dos" if rust else "dosbox", real_mode=rust, deterministic=profile == "fixed")
    if rust:
        options["native_extensions"] = True
    with ZController.open(db, executable, game, actions, debugger_options=options) as z:
        d = z.ctx.d
        yield z
    with Project(db) as p:
        row, = p.debug_runs()["runs"]
        assert row["ended"] and row["id"] == d.run_id
        closed, = (r["evidence"] for r in p.debug_events(d.run_id)["events"] if r["operation"] == "close")
        assert closed["process_reaped"] is True and closed["state"] == row["state"] == ("closed" if rust else "exited")
        if not rust:
            assert d.rpc.process.returncode == 0 and closed["stop_reason"] == {"kind": "program_exit"}
        assert row["metadata"]["source_sha256"] == hashlib.sha256(PROGRAMS[name]).hexdigest()
        assert row["metadata"]["emulator_sha256"] == hashlib.sha256(Path(executable).expanduser().read_bytes()).hexdigest()


def _entry_checkpoint(z, boot):
    """Only one explicit pre-execution refusal permits replacing this owner."""
    reply = z.handle({"verb": "session-save", "params": {"slot": "startup"}})
    if reply["ok"]:
        return reply["result"]
    failure = reply["error"]
    if (failure.get("type") != "DebuggerError" or
            failure.get("message") != "VGA mode change is pending; checkpoint refused (STATE_FAILED)"):
        raise AssertionError(failure)
    after = z.ctx.d.registers()
    assert not z.ctx._session_slots
    assert all(after[k] == boot[k] for k in (
        "cpu_mode", "instruction_pointer", "general", "segments", "flags", "state_revision", "session_id"))
    return None


@contextmanager
def opened(folder, name, profile):
    rust = profile != "dosbox"
    for attempt in range(1 if rust else 3):
        # A DOSBox-X startup can still be finishing its video mode change.
        # Each refused instance closes at entry with an independent journal.
        work = folder if rust else folder / f"entry-{attempt}"
        with _launched(work, name, profile) as z:
            d = z.ctx.d
            if not rust:
                from native_fixture import prepare_native_fixture

                # Settle VGA before sampling the restored entry state.
                prepare_native_fixture(d)
                boot = d.registers()
                assert boot["cpu_mode"] == "real" and int(boot["instruction_pointer"], 16) == 0x100
                initial = _entry_checkpoint(z, boot)
                if initial is None:
                    continue
            listing = ok(z, "list")
            if rust and not d._native_feature("near_frame_v1"):
                assert set(listing["builtins"]) & VERBS == {"call"}
                pytest.skip("this build does not negotiate the assisted near-call frame")
            assert VERBS <= listing["builtins"].keys()
            assert VERBS <= listing["builtin_parameters"].keys()
            assert not listing.get("unavailable_builtins")
            status = ok(z, "call", method="session.status")
            assert status["state"] in ("stopped", "paused")
            capabilities = ok(z, "call", method="agent.capabilities")
            keyboard = ok(z, "call", method="input.keyboard.state")
            assert keyboard["keyboard"]["pending_events"] == keyboard["keyboard"]["owned_keys"] == 0
            if rust:
                assert set(listing["builtin_parameters"]["call"]["methods"]) == {
                    "session.status", "state.get_registers", "memory.read", "agent.capabilities", "input.keyboard.state"}
                assert capabilities == status["capabilities"] and "near_frame_v1" in capabilities["native_features"]
                assert keyboard["run"] == status["run"] == d.run_id
            else:
                assert capabilities["input"] == d.rpc.capabilities["input"]
            base = d.runtime_base if name != "orbit" else 0x240000
            count = 27 if name != "orbit" else 72
            ready = base + (96 if name != "orbit" else 0)
            if rust:
                reply = d.step(count, timeout_ms=30000)
                assert reply["outcome"] == "step" and reply["steps"] == count
            else:
                # Do not infer the boundary from the number of controller
                # steps. DOSBox-X can advance through the SS shadow at once.
                for _ in range(count):
                    if step(d) == ready:
                        break
            regs = d.registers()
            assert int(regs["instruction_pointer"], 16) == ready
            assert regs["cpu_mode"] == "protected" and int(regs["segments"]["cs"], 16) == 8
            assert int(regs["general"]["eax"], 16) == 3
            if rust:
                assert d.metadata["deterministic"] is (profile == "fixed")
                assert clock(z)["icount"] > 0
            try:
                yield z, base
            finally:
                if not rust:
                    reset = ok(z, "session-restore", slot="startup")
                    assert reset["run"] == initial["run"] == d.run_id and reset["sha256"] == initial["sha256"]
                    restored = d.registers()
                    assert all(restored[k] == boot[k] for k in ("cpu_mode", "instruction_pointer", "general", "segments"))
            return
    pytest.fail("DOSBox-X refused all three real-mode entry checkpoints")


def step(d):
    result = d.call("execution.step", {"mode": "into"})
    assert result["stop_reason"]["kind"] == "step"
    return int(result["registers"]["instruction_pointer"], 16)


def ok(z, verb, **params):
    reply = z.handle(dict(verb=verb, params=params))
    assert reply["ok"], reply.get("error")
    return reply["result"]


def read(z, address, length):
    location = dict(space="linear", offset=f"0x{address:08X}")
    data = ok(z, "call", method="memory.read", params=dict(address=location, view="ram", length=length))
    value = base64.b64decode(data["data_base64"], validate=True)
    assert len(value) == length
    return value


def clock(z):
    """Read the negotiated Rust clock. DOSBox-X has a different stop API."""
    d = z.ctx.d
    status = d.status()
    assert status["paused"] and status["run"] == d.run_id
    assert status["instance"] == d.probe.native_instance
    assert status["cpu_mode"] == "protected" and status["program"]
    assert status["stop"]["seq"] == status["stop_seq"]
    assert status["stop"]["icount"] == status["icount"]
    ns = status["activity"]["emulated_ns"]
    assert type(ns) is int and ns >= 0
    timing = status.get("deterministic")
    if d.metadata["deterministic"]:
        assert timing["emulated_ms"] == ns // 1_000_000
    else:
        assert not timing
    fields = ("run", "instance", "program", "icount", "stop_seq", "state_seq", "cs_ip", "stop")
    return {key: status[key] for key in fields} | {"ns": ns}


@contextmanager
def elapsed(z, profile, steps):
    if profile == "dosbox":
        yield
        return
    before = clock(z)
    yield
    after = clock(z)
    for key in ("run", "instance", "program"):
        assert after[key] == before[key]
    assert after["icount"] - before["icount"] == steps
    if steps:
        assert after["state_seq"] > before["state_seq"]
        assert after["ns"] >= before["ns"]
    else:
        assert after == before


def cpu(z):
    regs = z.ctx.d.registers()
    esp = int(regs["general"]["esp"], 16)
    return ({k: regs[k] for k in ("general", "flags", "segments", "instruction_pointer")},
            read(z, esp - 4096, 4096) + read(z, esp, 16))


def check(z, name, base, ip, eax, score, last, display=bytes(8)):
    """Compare with the authored bytes, including data untouched by the call."""
    orbit = name == "orbit"
    data = base + (128 if orbit else 256)
    regs = z.ctx.d.registers()
    assert regs["cpu_mode"] == "protected" and not int(regs["flags"], 16) & 0x20000
    assert tuple(int(regs["segments"][s], 16) for s in ("cs", "ss", "ds", "es")) == (8, 16, 16, 16)
    assert int(regs["instruction_pointer"], 16) == base + ip
    expected = dict(eax=eax, ebx=base, edi=data, esp=0x250000 if orbit else base + 0x1200)
    if orbit:
        expected["edx"] = base + 136
        assert read(z, base, 128) == PROGRAMS[name][256:384]
        title = b"ORBIT\0\0\0"
    else:
        for lo, hi in ((0x40, 0x82), (0xb0, 0x100)):
            assert read(z, base + lo, hi - lo) == PROGRAMS[name][lo:hi]
        title = b"STARS!7\0"
    for key, value in expected.items():
        assert int(regs["general"][key], 16) == value, key
    assert read(z, data, 24) == score.to_bytes(4, "little") + last.to_bytes(4, "little") + title + display


def snapshot(z, base):
    # The first 280 bytes cover both code ranges, the original strings
    # and the complete mutable data of either program.
    assert not z.ctx.d._native_control_ids()
    for key in ("native_capture_pending", "native_call_pending", "native_contract_pending"):
        assert key not in z.ctx.state
    return clock(z), cpu(z), read(z, base, 280)


def refuse(z, base, reason, verb="invoke-captured-call", **params):
    before = snapshot(z, base)
    reply = z.handle(dict(verb=verb, params=params))
    assert not reply["ok"], verb
    assert snapshot(z, base) == before
    assert reply["error"]["type"] == "ValueError", reply["error"]
    assert reason in reply["error"]["message"], reply["error"]


def capture(result, profile, site, entry, eax, steps):
    assert result["status"] == "returned"
    assert result["callsite"] == site and result["entry"] == entry
    assert result["return_address"] == site + 5
    assert result["returned_stack_matches"] and result["returned_segments_match"]
    assert int(result["returned_eax"], 16) == eax
    if profile != "dosbox":
        assert result["return_address_matches"] and result["retired_instructions"] == steps


@pytest.mark.parametrize("profile", ["fixed", "ordinary", "dosbox"])
def test_genuine_award_retains_only_callee_effects(tmp_path, profile):
    with opened(tmp_path, "tally", profile) as (z, base):
        before = cpu(z)
        check(z, "tally", base, 96, 3, 0, 0)
        signature = PROGRAMS["tally"][208:224].hex()
        options = dict(entry=base + 208, boundary=base + 96, code_selector=8, args={"EAX": 7})
        if profile != "dosbox":
            refuse(z, base, "Callee signature differs", "invoke-native", expected_hex="00" * 16, **options)
        # Direct entry executes only the four instructions of award.
        with elapsed(z, profile, 4):
            result = ok(z, "invoke-native", expected_hex=signature, **options)
        assert int(result["returned_eax"], 16) == 7 and result["stack_restored"]
        assert result["code_restored"] and result["registers_restored"]
        assert cpu(z) == before
        check(z, "tally", base, 96, 3, 7, 7)
        with elapsed(z, profile, 6):
            saved = ok(z, "capture-native-call", name="award", callsite=base + 176, code_selector=8,
                       argument_registers=["eax", "edi"], argument_bytes=24, guest_ms=200, timeout_ms=45000)
        capture(saved, profile, base + 176, base + 208, 10, 5)
        assert saved["signature_hex"] == signature
        assert [a["value"] for a in saved["arguments"]] == [3, base + 256]
        assert saved["argument_changes"]["bytes_changed"] == 2
        check(z, "tally", base, 181, 10, 10, 3)
        interrupted = cpu(z)
        if profile != "dosbox":
            refuse(z, base, "continuation was never observed", name="award", continuation_steps=1)
        with elapsed(z, profile, 5):
            returned = ok(z, "invoke-captured-call", name="award", args={"eax": 11},
                          guest_ms=200, timeout_ms=45000)
        assert int(returned["returned_eax"], 16) == 21
        assert returned["cpu_restored"] and returned["stack_window_restored"]
        assert cpu(z) == interrupted
        check(z, "tally", base, 181, 10, 21, 11)
        if profile != "dosbox":
            assert not returned["code_patched"] and not result["code_patched"]
            assert not z.ctx.d._native_control_ids()


@pytest.mark.parametrize("profile", ["fixed", "ordinary", "dosbox"])
def test_extended_points_trigger_continuation_and_string_replay(tmp_path, profile):
    with opened(tmp_path, "orbit", profile) as (z, base):
        check(z, "orbit", base, 0, 3, 0, 0)
        watch = "native-capture-watch"
        arm = dict(op="arm", name="award", callsites=[base + 48, base + 54], code_selector=8,
                   argument_registers=["eax", "edi"], continuation_steps=1, guest_ms=200, timeout_ms=45000)
        ready = cpu(z)
        with elapsed(z, profile, 0):
            assert len(ok(z, watch, **arm)["breakpoints"]) == 2
            cancelled = ok(z, watch, op="cancel")
            assert cancelled["phase"] == "cancelled" and not cancelled["breakpoints"]
        assert cpu(z) == ready
        check(z, "orbit", base, 0, 3, 0, 0)
        if profile != "dosbox":
            assert not z.ctx.d._native_control_ids()
        assert ok(z, watch, **arm)["phase"] == "armed"
        ok(z, "run", guest_ms=80, fast_forward=False, stop_on_hook=True)
        hit = ok(z, watch, op="status")
        assert hit["candidate_hit"] and hit["hit_callsite"] == base + 48
        finished = ok(z, watch, op="finish")
        assert finished["watch"]["phase"] == "finished" and not finished["watch"]["breakpoints"]
        saved = finished["capture"]
        capture(saved, profile, base + 48, base + 80, 3, 5)
        assert len(saved["continuation"]) == 1 and saved["continuation"][0]["address"] == base + 53
        check(z, "orbit", base, 54, 3, 3, 3)
        at_call = cpu(z)
        with elapsed(z, profile, 6):
            award = ok(z, "invoke-captured-call", contract=saved["path"], args={"EAX": 8},
                       continuation_steps=1, guest_ms=200, timeout_ms=45000)
        assert int(award["returned_eax"], 16) == 11 and cpu(z) == at_call
        check(z, "orbit", base, 54, 3, 11, 8)
        opts = dict(callsite=base + 54, code_selector=8, argument_registers=["edx", "edi"],
                    argument_bytes=24, timeout_ms=45000, guest_ms=200)
        with elapsed(z, profile, 0):
            sample = ok(z, "capture-native-call", name="peek", execute=False, **opts)
        assert sample["status"] == "inputs_observed" and cpu(z) == at_call
        assert sample["arguments"][0]["c_string"] == "ORBIT"
        assert [a["value"] for a in sample["arguments"]] == [base + 136, base + 128]
        check(z, "orbit", base, 54, 3, 11, 8)
        if profile != "dosbox":
            refuse(z, base, "Expected a returned call", name="peek")
        with elapsed(z, profile, 42):
            badge = ok(z, "capture-native-call", name="badge", **opts)
        capture(badge, profile, base + 54, base + 96, 5, 42)
        check(z, "orbit", base, 59, 5, 11, 8, b"ORBIT\0\0\0")
        before = cpu(z)
        if profile != "dosbox":
            refuse(z, base, "observed string capacity", name="badge", string_args={"edx": "EXCESS"})
            refuse(z, base, "conflict with integer arguments", name="badge",
                   args={"EDX": base + 136}, string_args={"edx": "GLOW"})
            forged = json.loads(Path(badge["path"]).read_text())
            forged["entry"] += 1
            refuse(z, base, "changed or superseded capture", contract=forged)
        # The guest writes a terminator and leaves all later bytes alone.
        # Each copied character takes seven instructions. The call,
        # setup, final NUL check, terminator and RET take seven more.
        for value, display in (("COMET", b"COMET\0\0\0"), ("GLOW", b"GLOW\0\0\0\0"),
                               ("X", b"X\0OW\0\0\0\0")):
            with elapsed(z, profile, 7 * (len(value) + 1)):
                swapped = ok(z, "invoke-captured-call", name="badge", string_args={"EDX": value},
                             guest_ms=200, timeout_ms=45000)
            assert int(swapped["returned_eax"], 16) == len(value)
            assert swapped["string_arguments_restored"] and swapped["cpu_restored"]
            assert swapped["stack_window_restored"] and cpu(z) == before
            check(z, "orbit", base, 59, 5, 11, 8, display)
        if profile != "dosbox":
            assert not z.ctx.d._native_control_ids()

        # Finish the current round and run through the next award.
        # A watch armed at its return NOP must now select the second site.
        with elapsed(z, profile, 9):
            if profile == "dosbox":
                for offset in (64, 0, 1, 48, 80, 83, 85, 87, 53):
                    assert step(z.ctx.d) == base + offset
            else:
                movement = z.ctx.d.step(9, timeout_ms=30000)
                assert movement["outcome"] == "step" and movement["steps"] == 9
        check(z, "orbit", base, 53, 14, 14, 3, b"X\0OW\0\0\0\0")
        second = dict(arm, name="next_badge", argument_registers=["edx", "edi"], continuation_steps=0,
                      output="proposed.json", summary=True)
        assert len(ok(z, watch, **second)["breakpoints"]) == 2
        ok(z, "run", guest_ms=80, fast_forward=False, stop_on_hook=True)
        hit = ok(z, watch, op="status")
        assert hit["candidate_hit"] and hit["hit_callsite"] == base + 54
        finished = ok(z, watch, op="finish", output="second-site.json", summary=False)
        assert finished["watch"]["phase"] == "finished" and not finished["watch"]["breakpoints"]
        record = dict(finished["capture"])
        path = Path(record.pop("path"))
        assert not (z.ctx.root / "proposed.json").exists() and path == z.ctx.root / "second-site.json"
        assert json.loads(path.read_text()) == record
        record["returned_eax"] = record["return_registers"]["general"]["eax"]
        capture(record, profile, base + 54, base + 96, 5, 42)
        check(z, "orbit", base, 59, 5, 14, 3, b"ORBIT\0\0\0")
        if profile != "dosbox":
            assert not z.ctx.d._native_control_ids()


def test_stale_guest_and_checkpoint_cannot_supply_an_observed_caller(tmp_path):
    with opened(tmp_path / "first", "tally", "fixed") as (z, base):
        check(z, "tally", base, 96, 3, 0, 0)
        first = clock(z)
        ok(z, "session-save", slot="before")
        options = dict(name="round", callsite=base + 176, code_selector=8, guest_ms=200,
                       timeout_ms=45000, argument_registers=["eax", "edi"], argument_bytes=24,
                       trigger=dict(verb="run", params=dict(guest_ms=60, fast_forward=False)))
        raw = ok(z, "capture-native-call", **options)
        capture(raw, "fixed", base + 176, base + 208, 3, 5)
        saved = json.loads(Path(raw["path"]).read_text())
        assert saved["runtime"]["run_id"] == first["run"]
        check(z, "tally", base, 181, 3, 3, 3)
        # Establish success for this exact JSON under its original owner.
        with elapsed(z, "fixed", 5):
            result = ok(z, "invoke-captured-call", contract=saved, guest_ms=200, timeout_ms=45000)
        assert int(result["returned_eax"], 16) == 6
        check(z, "tally", base, 181, 3, 6, 3)
        retained = snapshot(z, base)
        # The first guest is still paused and its observation is current.
        # Separate databases may assign the same run label.
        with opened(tmp_path / "second", "tally", "fixed") as (other, other_base):
            assert clock(other)["instance"] != first["instance"]
            check(other, "tally", other_base, 96, 3, 0, 0)
            refuse(other, other_base, "another live runtime", contract=saved)
        assert snapshot(z, base) == retained
        ok(z, "session-restore", slot="before")
        restored = clock(z)
        assert restored["instance"] == first["instance"] and restored["run"] == first["run"]
        assert restored["state_seq"] > retained[0]["state_seq"]
        assert restored["icount"] == first["icount"] and restored["ns"] == first["ns"]
        check(z, "tally", base, 96, 3, 0, 0)
        refuse(z, base, "unknown captured name", name="round")
        refuse(z, base, "changed or superseded capture", contract=saved)
        # A new observation at the same address is valid after the load.
        fresh = ok(z, "capture-native-call", **options)
        capture(fresh, "fixed", base + 176, base + 208, 3, 5)
        assert fresh["mark"] != saved["mark"]
        refuse(z, base, "changed or superseded capture", contract=saved)
        with elapsed(z, "fixed", 5):
            current = ok(z, "invoke-captured-call", name="round", args={"EAX": 4},
                         guest_ms=200, timeout_ms=45000)
        assert int(current["returned_eax"], 16) == 7
        check(z, "tally", base, 181, 3, 7, 4)
        assert not z.ctx.d._native_control_ids()


def verify_label(z, profile, base, caller, original, count, display):
    assert (cpu(z), read(z, base + 0x1210, 240)) == caller
    assert read(z, base, 256) == original
    output = count.to_bytes(4, "little") + display
    assert read(z, base + 256, 256) == output + PROGRAMS["label"][276:512]
    assert "native_call_pending" not in z.ctx.state
    if profile != "dosbox":
        assert not z.ctx.d._native_control_ids()


@pytest.mark.parametrize("profile", ["fixed", "ordinary", "dosbox"])
def test_inert_label_in_eax_has_a_fifteen_byte_limit(tmp_path, profile):
    with opened(tmp_path, "label", profile) as (z, base):
        regs = z.ctx.d.registers()
        assert regs["cpu_mode"] == "protected" and not int(regs["flags"], 16) & 0x20000
        assert int(regs["instruction_pointer"], 16) == base + 96
        assert tuple(int(regs["segments"][s], 16) for s in ("cs", "ss", "ds", "es")) == (8, 16, 16, 16)
        for reg, expected in dict(eax=3, ebx=base, edi=base + 256, esp=base + 0x1200).items():
            assert int(regs["general"][reg], 16) == expected
        caller = cpu(z), read(z, base + 0x1210, 240)
        original = read(z, base, 256)
        # Only the relocation records change during boot.
        relocated = bytearray(PROGRAMS["label"][:256])
        relocated[0x88:0x8c] = (base + 0x40).to_bytes(4, "little")
        relocated[0x92:0x96] = (base + 0x98).to_bytes(4, "little")
        assert original == relocated
        count, display = 0xffffffff, b"." * 16
        verify_label(z, profile, base, caller, original, count, display)
        options = dict(entry=base + 208, boundary=base + 96, code_selector=8,
                       expected_hex=PROGRAMS["label"][208:224].hex())
        longest = "ALPHA BRAVO 123"
        with elapsed(z, profile, 0):
            rejected = z.handle(dict(verb="invoke-native", params=dict(options, directory=longest + "!")))
        assert not rejected["ok"] and rejected["error"]["type"] == "ValueError"
        reason = "16 bytes including NUL" if profile == "dosbox" else "observed string capacity"
        assert reason in rejected["error"]["message"]
        verify_label(z, profile, base, caller, original, count, display)

        # The first successful call fills the cell. Each shorter call
        # writes through its own NUL only and leaves a known suffix.
        for text, steps, expected in (
            (longest, 110, b"ALPHA BRAVO 123\0"),
            ("Z", 15, b"Z\0PHA BRAVO 123\0"),
            ("", 8, b"\0\0PHA BRAVO 123\0"),
        ):
            with elapsed(z, profile, steps):
                result = ok(z, "invoke-native", directory=text, **options)
            assert int(result["returned_eax"], 16) == len(text)
            assert result["registers_restored"] and result["stack_restored"] and result["code_restored"]
            assert result["stack_window_bytes"] == 4112 and result["ui_input"] is False
            if profile != "dosbox":
                assert result["code_patched"] is False
            verify_label(z, profile, base, caller, original, len(text), expected)
