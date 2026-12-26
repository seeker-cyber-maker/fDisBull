"""Guarded fetch receipts, stock fallback and actual self-reading COM overlays."""
import json
import os
from copy import deepcopy
from types import SimpleNamespace

import pytest

from fdisbull.rust_dos_native_fetch import can_replace, guarded_step
from fdisbull.rust_dos_probe import RustDOSEditConflict, RustDOSProbeError
from test_rust_dos_layers import machine


NATIVE = os.environ.get("FDISBULL_NATIVE_RUST_DOS_BIN")
LIVE = pytest.mark.skipif(not NATIVE, reason="requires FDISBULL_NATIVE_RUST_DOS_BIN")


def _fixture():
    program = dict(name="LOOP.COM", psp="1000", entry="1000:0100")
    regs = dict.fromkeys("eax ebx ecx edx esi edi esp ebp eflags ss es fs gs".split(), 0)
    regs.update(eip=0x100, cs=0x1000, ds=0x1000)
    before = dict(state_seq=9, stop_seq=8, icount=0, program=program["name"], cpu_mode="real",
                  address="1000:0100", execution_bytes="a10001", ram_bytes="b83412", registers=regs)
    initial = dict(before, instance="instance", current_psp="1000", paused=True, quiescent=True,
                   breakpoints=0, watchpoints=0, input_queue=0, cpu_state="Running", cs_ip=program["entry"],
                   stop=dict(program=program, seq=8), trace=dict(enabled=False, active=False))
    fetch = dict(op=10, stop_seq_before=8, icount_before=0, cs_ip_before=program["entry"], physical=0x10100,
                 expected="B8 34 12", effective="A1 00 01", dispatched=True, verified=True, substitution=True, data=None)
    raw = {k: format(v, "08X" if k.startswith("e") and k != "es" else "04X")
           for k, v in dict(regs, eax=0x34b8, eip=0x103).items()}
    raw.update(ax="34B8", ip="0103", flags="0000", cr0="00000000",
               system=dict(mode="real", code32=False, segments=dict(cs=dict(
                   selector="1000", attr="0093", base="00010000", limit="0000FFFF"))))
    stop = dict(seq=12, type="paused", op=10, fetch=fetch, registers=raw, reason="step", icount=1, cs_ip="1000:0103")
    reply = dict(stop, paused=True, state_seq=12, stop_seq=12, stop=stop)
    after = dict(initial, stop=stop, icount=1, cs_ip=stop["cs_ip"], state_seq=12, stop_seq=12)
    calls = []

    def dispatch(action, payload, **kwargs):
        calls.append((action, payload, kwargs))
        return reply

    session = SimpleNamespace(initial_stop=initial, _native_feature=lambda name: name == "step_fetch_accumulator_v1",
                              closed=False, _raw_status=lambda: after, memory=lambda *a, **k: dict(hex="b83412"),
                              probe=SimpleNamespace(native_control=dispatch,
                                                    registers=lambda: dict(raw, state_seq=12, stop_seq=12)))
    session._close_after_error = lambda error: setattr(session, "closed", True)
    return session, before, initial, reply, calls


def test_guard_binds_program_original_bytes_and_current_revision():
    session, before, initial, reply, calls = _fixture()
    after, raw, fetch = guarded_step(session, before, initial, timeout=2)
    assert calls == [("step_fetch", dict(program=initial["stop"]["program"], stop_seq=8,
                                         cs_ip="1000:0100", expected=[184, 52, 18], code=[161, 0, 1]),
                      dict(if_state_seq=9, timeout=2))]
    assert after["stop"]["fetch"] == fetch == reply["fetch"]
    assert raw["eax"] == "000034B8" and not session.closed


@pytest.mark.parametrize("fault", [
    "ip", "ax", "flags", "cr0", "code32", "alias-lost", "aliases-agree-but-wrong",
    "float-seq", "float-op", "integer-verified", "integer-dispatched",
])
def test_stop_and_live_register_evidence_require_the_same_typed_values(fault):
    session, before, initial, reply, calls = _fixture()
    raw = deepcopy(session.probe.registers())
    after = deepcopy(session._raw_status())
    session.probe.registers = lambda: raw
    session._raw_status = lambda: after
    if fault in ("ip", "ax", "flags"):
        raw[fault] = "FFFF"
    elif fault == "cr0":
        raw["cr0"] = "00000010"
    elif fault == "code32":
        raw["system"]["code32"] = True
    elif fault == "alias-lost":
        del raw["ax"]
    elif fault == "aliases-agree-but-wrong":
        raw["ax"] = after["stop"]["registers"]["ax"] = reply["registers"]["ax"] = "FFFF"
    elif fault.startswith("float-"):
        field = fault.removeprefix("float-")
        # The endpoint still has a proper integer. Two matching journal
        # values cannot relax the required type.
        after["stop"][field] = reply["stop"][field] = float(reply["stop"][field])
    else:
        after["stop"]["fetch"][fault.removeprefix("integer-")] = 1
    with pytest.raises(RustDOSProbeError):
        guarded_step(session, before, initial, timeout=2)
    assert len(calls) == 1 and session.closed


@pytest.mark.parametrize("corruption", ["verified", "op", "icount", "ram", "effective", "lost", "superseded"])
def test_uncertain_dispatch_never_replays(corruption):
    session, before, initial, reply, calls = _fixture()
    if corruption == "lost":
        def lost(*args, **kwargs):
            calls.append(args)
            raise TimeoutError("lost reply")
        session.probe.native_control = lost
    elif corruption == "ram":
        session.memory = lambda *a, **k: dict(hex="a10001")
    elif corruption == "superseded":
        reply["superseded_by"] = 11
    elif corruption == "icount":
        reply["icount"] = True
    else:
        reply["fetch"][corruption] = dict(verified=False, op=11, effective="90")[corruption]
    with pytest.raises((TimeoutError, RustDOSProbeError)):
        guarded_step(session, before, initial, timeout=1)
    assert len(calls) == 1 and session.closed


@pytest.mark.parametrize("moved", [True, False])
def test_guard_refusal_preserves_only_the_unchanged_stop(moved):
    session, before, initial, _, calls = _fixture()

    def refused(*args, **kwargs):
        calls.append(args)
        raise RustDOSEditConflict("precondition refused")

    session.probe.native_control = refused
    if not moved:
        session._raw_status = lambda: initial
    with pytest.raises(RustDOSEditConflict):
        guarded_step(session, before, initial, timeout=1)
    assert session.closed is moved and len(calls) == 1


def test_ineligible_stop_or_instruction_never_selects_replacement():
    session, before, initial, _, calls = _fixture()
    for change in (dict(breakpoints=1), dict(watchpoints=1), dict(input_queue=1), dict(quiescent=False),
                   dict(trace=dict(enabled=True, active=True)), dict(current_psp="2000"), dict(state_seq=10)):
        assert not can_replace(session, before, dict(initial, **change))
    for code in ("a30001", "b93412", "a1ffff", "b83412", "909090"):
        assert not can_replace(session, dict(before, execution_bytes=code), initial)
    del session._native_feature
    assert not can_replace(session, before, initial)
    assert not calls


@LIVE
@pytest.mark.parametrize("real_mode", [True, False])
def test_native_self_read_and_mixed_steps(tmp_path, real_mode):
    base = "b83412 404040 4040 404040 40 90".replace(" ", "")
    patch = "a10001 a00001 b012 b87856 90 f8".replace(" ", "")
    with machine(tmp_path, base + "ebfe") as p, p.debugger(
            NATIVE, tmp_path / "game", backend="rust-dos", real_mode=real_mode,
            deterministic=True, native_extensions=True) as d:
        d.layer_patch("read original", "1000:0100", kind="execute", expected_hex=base, data_hex=patch)
        initial = d.status()
        first = d.step()
        row, = first["substitutions"]
        assert first["native_fetch_overlay"] and first["last_transition"] == "native_fetch"
        assert first["native_steps"] == first["native_fetch_steps"] == 1
        assert row["fetch"]["verified"] and row["native_fetch"]
        assert row["patch_bytes_written"] == row["guest_ram_bytes_written"] == 0
        assert row["data_accesses"][0]["before_hex"] == "b834"
        assert row["data_accesses"][0]["hardware_bus_observed"] is False
        assert int(d.registers()["general"]["eax"], 16) & 0xffff == 0x34b8
        rest = d.step(count=5)
        assert rest["native_steps"] == rest["native_fetch_steps"] == 4
        assert rest["last_transition"] == "paused_substitution"
        assert rest["status"]["icount"] == initial["icount"] + 5
        assert int(d.registers()["general"]["eax"], 16) & 0xffff == 0x5678
        assert d.memory("1000:0100", length=len(base)//2)["hex"] == base


@LIVE
def test_fetch_receipt_separates_searchable_intervals(tmp_path):
    with machine(tmp_path, "90b8341290ebfe") as p, p.debugger(
            NATIVE, tmp_path / "game", backend="rust-dos", native_extensions=True, deterministic=True) as d:
        d.layer_patch("read original", "1000:0101", kind="execute", expected_hex="b83412", data_hex="a10101")
        result = d.trace(count=3, view="layered", timeout_ms=10000)
        path = tmp_path / "trace.json"
        p.debug_export(result["artifact"], path)
        doc = json.loads(path.read_bytes())
        assert doc["native_fetch_overlay"] and doc["native_steps"] == 3
        assert doc["substitutions"] == doc["native_fetch_steps"] == 1
        assert [i["first_event"] for i in doc["native_traces"]] == [0, 2]
        event = doc["events"][1]
        assert event["native_fetch"] and "native_trace_index" not in event
        assert event["substitution"]["fetch"]["verified"]
        assert event["register_changes"]["eax"] & 0xffff == 0x34b8


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
def test_active_native_breakpoint_keeps_paused_substitution(tmp_path, monkeypatch):
    with machine(tmp_path, "b83412ebfe") as p, p.debugger(
            os.environ["RUST_DOS_BIN"], tmp_path / "game", backend="rust-dos", deterministic=True) as d:
        d.layer_patch("read original", "1000:0100", kind="execute", expected_hex="b83412", data_hex="a10001")
        d.breakpoint("1000:0103", view="execute")
        monkeypatch.setattr(d, "_native_feature", lambda name: name == "step_fetch_accumulator_v1", raising=False)
        result = d.run(timeout_ms=5000)
        assert result["outcome"] == "breakpoint" and result["last_transition"] == "paused_substitution"
        assert result["native_steps"] == result["native_fetch_steps"] == 0
        assert not result["native_fetch_overlay"]
        assert int(d.registers()["general"]["eax"], 16) & 0xffff == 0x34b8


def test_extended_immediates_need_both_features_and_exact_encoding():
    session, before, initial, _, calls = _fixture()
    for op in range(8):
        for code in (bytes([0xb0 + op, 0xef]), bytes([0xb8 + op, 0xef, 0xcd]),
                     bytes([0x66, 0xb8 + op, 0xef, 0xcd, 0xab, 0x89])):
            row = dict(before, execution_bytes=code.hex(), ram_bytes="90" * len(code))
            session._native_feature = lambda name: name == "step_fetch_accumulator_v1"
            assert can_replace(session, row, initial) is (not op and len(code) <= 3)
            session._native_feature = lambda name: name == "step_fetch_mov_imm_v1"
            assert not can_replace(session, row, initial)
            session._native_feature = lambda name: True
            assert can_replace(session, row, initial)
    for code in ("66b001", "66b8112233", "66b81122334455", "6666b811223344", "67b811223344", "66a10001"):
        assert not can_replace(session, dict(before, execution_bytes=code, ram_bytes="90" * (len(code)//2)), initial)
    assert not calls


@LIVE
def test_native_extended_aliases(tmp_path):
    patch = "66bb78563412b712b356b93412"
    base = "90" * (len(patch) // 2)
    with machine(tmp_path, base + "ebfe") as p, p.debugger(
            NATIVE, tmp_path / "game", backend="rust-dos", native_extensions=True, deterministic=True) as d:
        d.layer_patch("wide aliases", "1000:0100", kind="execute", expected_hex=base, data_hex=patch)
        hit = d.step(count=4)
        assert hit["native_fetch_steps"] == hit["native_steps"] == 4
        assert all(row["fetch"]["verified"] for row in hit["substitutions"])
        values = d.registers()["general"]
        assert int(values["ebx"], 16) == 0x12341256 and int(values["ecx"], 16) & 0xffff == 0x1234
        assert d.memory("1000:0100", length=len(patch) // 2)["hex"] == base


@pytest.mark.skipif(not os.environ.get("FDISBULL_DOSBOX"), reason="requires FDISBULL_DOSBOX")
@pytest.mark.parametrize("native", [False, True])
def test_wide_mz_immediate_matches_dosbox_and_keeps_ram(tmp_path, native):
    from fdisbull.project import Project
    from test_dos_loader import mz_file
    from test_rust_dos_differential import CODE, _observe

    binary = NATIVE if native else os.environ.get("RUST_DOS_BIN")
    if not binary:
        pytest.skip("requires FDISBULL_NATIVE_RUST_DOS_BIN" if native else "requires RUST_DOS_BIN")
    game = tmp_path / "game"
    game.mkdir()
    target = game / "TRIAL.EXE"
    image = mz_file(CODE.ljust(512, b"\0"), ss=0, sp=0x1f0)
    target.write_bytes(image)
    with Project.create(tmp_path / "trial.fdb", target) as p:
        p.analyze(max_instructions=20)
        overlay = p.debug_layer("wide immediate", kind="execute", patches=[
            dict(address="1000:0008", expected_hex="11110000", data_hex="78563412")])["layer"]
        observations = []
        for backend, exe in (("dosbox", os.environ["FDISBULL_DOSBOX"]), ("rust-dos", binary)):
            rust = backend == "rust-dos"
            options = dict(native_extensions=True) if rust and native else {}
            with p.debugger(exe, game, backend=backend, deterministic=rust, **options) as d:
                point = d.breakpoint("1000:0006")
                assert d.run(timeout_ms=5000)["outcome"] == "breakpoint"
                d.delete_breakpoint(point["breakpoint_id"])
                d.layers([overlay])
                if rust:
                    hit = d.step(count=2)
                    assert hit["native_fetch_steps"] == int(native) and hit["native_steps"] == 1 + int(native)
                    row, = hit["substitutions"]
                    assert row["native_fetch"] is native and row["execution_bytes"] == "66b878563412"
                    if native:
                        assert row["fetch"]["verified"] and row["fetch"]["substitution"]
                else:
                    d.breakpoint("1000:0010")
                    assert d.run(timeout_ms=5000)["outcome"] == "breakpoint"
                observations.append(_observe(d))
                assert d.memory("1000:0006", length=6)["hex"] == "66b811110000"
        assert observations == [(0x10, 0x12345678, 0x1111, "00000000")] * 2
    assert target.read_bytes() == image


def test_integer_fetch_feature_is_narrow_and_independent():
    session, before, initial, _, _ = _fixture()
    before["registers"].update(ebx=0xfffe, esi=0x102)
    for code in ("40", "4f", "7400", "ebfe", "e101", "e300", "8b18", "8a260001"):
        row = dict(before, execution_bytes=code, ram_bytes="90" * (len(code) // 2))
        session._native_feature = lambda name: name != "step_fetch_integer_v1"
        assert not can_replace(session, row, initial)
        session._native_feature = lambda name: name in ("step_fetch_integer_v1", "step_fetch_accumulator_v1")
        assert can_replace(session, row, initial)
    for code in ("8900", "8b06ffff", "8b5600", "8b06", "8bc0", "6640", "74", "eb0000", "f340", "e90000"):
        row = dict(before, execution_bytes=code, ram_bytes="90" * (len(code) // 2))
        assert not can_replace(session, row, initial)


@pytest.mark.parametrize("wrong", [False, True])
def test_branch_receipt_uses_predicted_target(wrong):
    session, before, initial, reply, calls = _fixture()
    session._native_feature = lambda name: True
    session.memory = lambda *a, **k: dict(hex="9090")
    before.update(execution_bytes="eb01", ram_bytes="9090")
    reply["fetch"].update(expected="90 90", effective="EB 01")
    reply["registers"].update(eax="00000000", ax="0000")
    if wrong:
        # A plausible sequential stop, consistent across the entire journal,
        # is still wrong for the independently decoded JMP +1.
        for record in (reply, reply["stop"], session._raw_status()):
            record["cs_ip"] = "1000:0102"
        reply["registers"].update(eip="00000102", ip="0102")
        with pytest.raises(RustDOSProbeError):
            guarded_step(session, before, initial, timeout=2, branch_ip=0x103)
    else:
        after, raw, _ = guarded_step(session, before, initial, timeout=2, branch_ip=0x103)
        assert after["cs_ip"] == "1000:0103" and raw["eip"] == "00000103"
    assert session.closed is wrong and len(calls) == 1


@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize("real_mode", [True, False])
def test_integer_overlay_branches_wrap_flags_and_read_original_code(tmp_path, native, real_mode):
    binary = NATIVE if native else os.environ.get("RUST_DOS_BIN")
    if not binary:
        pytest.skip("requires FDISBULL_NATIVE_RUST_DOS_BIN" if native else "requires RUST_DOS_BIN")
    # AX=7FFF, BX+SI wraps to 0100, CX=2, STC. INC sets OF and preserves CF.
    setup = bytes.fromhex("b8ff7f bbfeff be0201 b90200 f9")
    # JO skips one DEC. Two INC iterations leave AX=8001, with CX=0.
    # Load BX from the original setup and AH from the first overlaid byte.
    patch = bytes.fromhex("40 7001 48 48 40 e2fd 8b18 8a260d01 7501 48 eb01 40")
    base = bytes([0x90]) * len(patch)
    image = setup + base + bytes.fromhex("ebfe")
    with machine(tmp_path, image.hex()) as p, p.debugger(
            binary, tmp_path / "game", backend="rust-dos", deterministic=True,
            native_extensions=native, real_mode=real_mode) as d:
        d.step(count=5)
        d.layer_patch("integer overlay", "1000:010d", kind="execute",
                      expected_hex=base.hex(), data_hex=patch.hex())
        before = d.status()["icount"]
        result = d.step(count=11)
        assert result["completed"] and result["native_fetch_steps"] == (11 if native else 0)
        assert result["status"]["icount"] == before + (11 if native else 0)
        rows = result["substitutions"]
        assert [r["changes"]["eip"] - 0x10d for r in rows] == [1, 4, 5, 6, 5, 6, 8, 10, 14, 17, 20]
        assert rows[0]["changes"]["eflags"] & 0x8d5 == 0x895
        assert rows[7]["data_accesses"][0]["before_hex"] == "b8ff"
        assert rows[8]["data_accesses"][0]["before_hex"] == "90"
        assert all(r["native_fetch"] is native and r["guest_ram_bytes_written"] == 0 for r in rows)
        if native:
            assert all(r["fetch"]["verified"] and r["fetch"]["substitution"] for r in rows)
        regs = d.registers()
        assert tuple(int(regs[k], 16) for k in ("ip", "ax", "bx", "cx")) == (0x121, 0x9001, 0xffb8, 0)
        assert d.memory("1000:0100", length=len(image))["hex"] == image.hex()


@pytest.mark.parametrize("change", [{}, {"op": 11}, {"verified": 1}])
def test_data_step_retains_its_stop_during_operand_readback(change):
    import time
    from unittest.mock import Mock

    from fdisbull.rust_dos_access import RustDOSAccessMixin
    from fdisbull.rust_dos_boundary import UnqualifiedBoundary

    d, before, initial, reply, calls = _fixture()
    before.update(ram_bytes="a10002", execution_bytes="a10002", project_address="0x100")
    raw = d.probe.registers()
    raw["system"]["segments"]["ds"] = dict(raw["system"]["segments"]["cs"], attr="0093")
    start = dict(raw, eip="00000100", ip="0100", eax="00000000", ax="0000", state_seq=9, stop_seq=8)
    d.probe.registers = Mock(side_effect=[start, raw])
    d._native_feature = lambda name: name == "step_data_moffs_v1"
    d._check_access_endpoint = RustDOSAccessMixin._check_access_endpoint.__get__(d)
    d.memory = lambda address, length: dict(hex="a10002" if address == before["address"] else "b834")
    data = dict(linear=0x10200, physical=0x10200, width=2, access="r", value=0x34b8,
                before="B8 34", after="B8 34", changed=False)
    reply["fetch"].update(substitution=False, data=data, expected="A1 00 02", effective="A1 00 02")
    after = d._raw_status()
    final = deepcopy(after)
    final["stop"]["fetch"].update(change)
    d._raw_status = Mock(side_effect=[initial, after, final])
    if change:
        with pytest.raises(UnqualifiedBoundary):
            RustDOSAccessMixin._access_transition(d, before, time.monotonic() + 5)
        assert d.closed
    else:
        _, operands = RustDOSAccessMixin._access_transition(d, before, time.monotonic() + 5)
        assert operands[0]["native_data_op"] == 10 and not d.closed
    assert [call[0] for call in calls] == ["step_data"]
