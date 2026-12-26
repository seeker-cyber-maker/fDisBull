"""Compare execute layers whose substituted operands read ordinary guest RAM."""
import os

import pytest

from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from fdisbull.rust_dos_probe import RustDOSProbeError
from test_rust_dos_layers import machine, start


pytestmark = pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
REFERENCE = pytest.mark.skipif(not os.environ.get("FDISBULL_DOSBOX"), reason="requires FDISBULL_DOSBOX")

# The overlaid MOV AX,[0100] must read B8 34 as data even at its own PC.
PATCH = bytes.fromhex("a10001 a38001 8306800101 8b1e8001 f7db 891e8201 d1068201 0fb6068301")
BASE = bytes.fromhex("b83412").ljust(len(PATCH), b"\x90")
TAIL = bytes.fromhex("8b0e8001 ebfe")
CODE = (BASE + TAIL).ljust(128, b"\0") + bytes.fromhex("0000 0000")


@REFERENCE
@pytest.mark.parametrize("real_mode", [False, True])
def test_substituted_rep_copies_its_own_underlay_then_scans(tmp_path, real_mode):
    # The MOVSB source starts at the overlaid instruction itself. The
    # following REPNE SCASB consumes only the first three copied bytes.
    intro = bytes.fromhex("be0901 bf8001 b90400")
    body = bytes.fromhex("f3a4 bf8001 b90400 b056 f2ae")
    base = bytes.fromhex("12345678").ljust(len(body), b"\x90")
    code = (intro + base + bytes.fromhex("ebfe")).ljust(132, b"\0")
    with machine(tmp_path, code.hex()) as project:
        layer = project.debug_layer("string copy", kind="execute", patches=[dict(
            address="1000:0109", expected_hex=base.hex(), data_hex=body.hex())])["layer"]
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            exe = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(exe, tmp_path / "game", backend=backend, deterministic=rust,
                                  real_mode=rust and real_mode) as d:
                d.layers([layer])
                d.breakpoint("1000:0115", view="execute")
                hit = d.run(timeout_ms=10000)
                assert hit["outcome"] == "breakpoint"
                regs = d.registers()["general"]
                assert [int(regs[k], 16) & 0xffff for k in ("esi", "edi", "ecx")] == [0x10d, 0x183, 1]
                assert d.memory("1000:0180", length=4)["hex"] == "12345678"
                assert d.memory("1000:0109", length=len(base))["hex"] == base.hex()
                if rust:
                    assert hit["native_steps"] == 3
                    copy, *_, scan = hit["substitutions"]
                    assert copy["guest_ram_bytes_written"] == 4
                    assert [op["access"] for op in copy["data_accesses"]] == ["r", "w"]
                    assert scan["data_accesses"][0]["repeat_count"] == 3
                    assert scan["data_accesses"][0]["before_hex"] == "123456"


@REFERENCE
def test_checked_execution_matches_far_alias_at_same_linear_address(tmp_path):
    # RETF to CS+1:0100, physically the same as the project's CS:0110.
    code = bytes.fromhex("0e 58 40 50 680001 cb").ljust(16, b"\x90") + b"\xeb\xfe" + bytes(14)
    with machine(tmp_path, code.hex()) as project:
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            exe = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(exe, tmp_path / "game", backend=backend, deterministic=rust) as d:
                base = int(d.registers()["cs"], 16)
                point = d.breakpoint("1000:0110", view="layered" if rust else "execute")
                hit = d.run(timeout_ms=5000)
                assert hit["outcome"] == "breakpoint"
                regs = d.registers()
                assert int(regs["cs"], 16) == base + 1 and int(regs["ip"], 16) == 0x100
                if rust:
                    assert hit["stop_reason"]["execution_breakpoint_ids"] == [point["breakpoint_id"]]
                    assert hit["stop_reason"]["execution_boundary"]["project_address"] == "0x10110"


@REFERENCE
@pytest.mark.parametrize("real_mode", [False, True])
def test_self_read_store_and_alu_under_execute_layer(tmp_path, real_mode):
    with machine(tmp_path, CODE.hex()) as project:
        layer = project.debug_layer("read original", kind="execute", patches=[
            dict(address="1000:0100", expected_hex=BASE.hex(), data_hex=PATCH.hex())])["layer"]
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            exe = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(exe, tmp_path / "game", backend=backend, deterministic=rust,
                                  real_mode=rust and real_mode) as d:
                d.layers([layer])
                stop = 0x100 + len(PATCH) + 4
                d.breakpoint(f"1000:{stop:04x}", view="execute")
                hit = d.run(timeout_ms=10000)
                assert hit["outcome"] == "breakpoint"
                regs = d.registers()
                assert int(regs["instruction_pointer"], 16) == stop
                assert [int(regs["general"][k], 16) & 0xffff for k in ("eax", "ebx", "ecx")] == [
                    0x96, 0xcb47, 0x34b9]
                assert d.memory("1000:0180", length=4)["hex"] == "b9348f96"
                assert d.memory("1000:0100", length=len(BASE))["hex"] == BASE.hex()
                if rust:
                    assert hit["native_steps"] == 1 and len(hit["substitutions"]) == 8
                    subs = hit["substitutions"]
                    assert subs[0]["data_accesses"][0]["before_hex"] == "b834"
                    assert [s["guest_ram_bytes_written"] for s in subs] == [0, 2, 2, 0, 0, 2, 2, 0]
                    assert all(s["native_fetch"] is False and s["patch_bytes_written"] == 0 for s in subs)
                    for item in subs:
                        assert all(op["hardware_bus_observed"] is False for op in item["data_accesses"])
    assert (tmp_path / "game/LOOP.COM").read_bytes() == CODE


def test_substituted_memory_write_must_preserve_underlay_and_layers(tmp_path):
    with machine(tmp_path, CODE.hex()) as project, start(project, tmp_path) as d:
        for instruction, target in [("a30101", "0101"), ("a38001", "0180"), ("a3ffff", "ffff")]:
            d.layer_patch(instruction, "1000:0100", kind="execute", expected_hex="b83412", data_hex=instruction)
            if target == "0180":
                d.layer_patch("literal", "1000:0180", kind="ram", expected_hex="0000", data_hex="fe00")
            before = d.status()
            old = d.memory("1000:0100", length=len(CODE))["hex"]
            with pytest.raises(UnqualifiedBoundary):
                d.step()
            assert d.memory("1000:0100", length=len(CODE))["hex"] == old
            assert d.status()["state_seq"] == before["state_seq"]
            d.layers([])


def test_substituted_write_reply_loss_reaps_before_cpu_update(tmp_path, monkeypatch):
    with machine(tmp_path, CODE.hex()) as project, start(project, tmp_path) as d:
        d.layer_patch("store", "1000:0100", kind="execute", expected_hex="b83412", data_hex="a38001")
        d.write_registers({"ax": {"expected": 0, "value": 0x34}})
        write = d.probe.write_memory
        called = []

        def lost(*args, **kwargs):
            called.append(write(*args, **kwargs))
            raise RustDOSProbeError("lost write reply")

        monkeypatch.setattr(d.probe, "write_memory", lost)
        with pytest.raises(RustDOSProbeError, match="lost write reply"):
            d.step()
        assert len(called) == 1 and d.closed and not project._live_debuggers


def test_layered_points_match_data_and_next_execution_with_restore(tmp_path):
    with machine(tmp_path, CODE.hex()) as project, start(project, tmp_path) as d:
        overlay = d.layer_patch("read and store", "1000:0100", kind="execute",
                                expected_hex=BASE.hex(), data_hex=PATCH.hex())["layer"]
        with pytest.raises(ValueError):
            d.breakpoint("1000:0100", view="instruction", access="r")
        original = d.breakpoint("1000:0101", view="layered", access="r")
        target = d.breakpoint("1000:0103", view="layered", access="x")
        destination = d.breakpoint("1000:0180", view="layered", access="w", length=2)
        saved = d.save_experiment("layered points", script={
            "format": "fdisbull-script-1", "backend": "rust-dos",
            "steps": [{"op": "run", "expect": "breakpoint"}]})
        with pytest.raises(ValueError):
            d.layers([])
        with pytest.raises(ValueError):
            d.breakpoint("1000:0180", access="rw", view="instruction")
        initial = d.status()
        hit = d.step(10)
        assert hit["steps"] == 1 and not hit["completed"] and hit["native_steps"] == 0
        assert hit["status"]["icount"] == initial["icount"]
        assert hit["stop"]["source"] == "paused_substitution" and not hit["stop"]["native_fetch"]
        assert hit["stop"]["registers_stage"] == "after-paused-substitution"
        assert hit["stop"]["native_kind"] is None and "native_stop" not in hit
        assert int(hit["stop"]["resume_pc"]["offset"], 16) == 0x103
        why = hit["stop_reason"]
        assert why["breakpoint_ids"] == [original["breakpoint_id"], target["breakpoint_id"]]
        assert why["execution_boundary"]["execution_bytes"] == "a38001"
        assert why["execution_boundary"]["ram_bytes"] == "909090"
        assert why["data_access"]["before_hex"] == "b834"
        assert not why["data_access"]["native_fetch"]
        write = d.run()
        assert write["breakpoint_id"] == destination["breakpoint_id"]
        assert write["stop_reason"]["data_access"]["after_hex"] == "b834"
        assert d.memory("1000:0100", length=len(BASE))["hex"] == BASE.hex()
        restored = d.restore_experiment(saved["artifact"])
        assert d.layers()["active"] == [overlay]
        assert d.memory("1000:0180", length=2)["hex"] == "0000"
        point = restored["controls"]["breakpoints"][original["breakpoint_id"]]
        assert point["breakpoint_id"] != original["breakpoint_id"]
        assert d.run()["breakpoint_id"] == point["breakpoint_id"]


def test_layered_trials_observe_alternate_data_then_restore(tmp_path):
    code = "b80100 a38001 ebfe" + "00" * 124
    with machine(tmp_path, code) as project, start(project, tmp_path) as d:
        point = d.breakpoint("1000:0180", length=2, access="w", view="layered")
        saved = d.save_experiment("write", script={
            "format": "fdisbull-script-1", "backend": "rust-dos",
            "steps": [{"op": "run", "expect": "breakpoint"}]},
            observations=[{"address": "1000:0180", "length": 2}])
        for kind in ("execute", "ram"):
            layer = project.debug_layer(kind, kind=kind, patches=[
                dict(address="1000:0101", expected_hex="0100", data_hex="2301")])["layer"]
            trial = d.compare_experiment(saved["artifact"], layers=[layer])
            assert trial["ok"] and trial["baseline_restored"], trial.get("error")
            assert trial["comparison"]["observed_difference"]
            assert trial["baseline"]["memory"][0]["hex"] == "0100"
            assert trial["layer"]["memory"][0]["hex"] == "2301"
            checked = trial["layer"]["observations"][0]["value"]["checked"]
            assert checked["native_steps"] == (1 if kind == "execute" else 2)
            assert checked["operands"][0]["native_fetch"] is True
            assert checked["operands"][0]["after_hex"] == "2301"
            assert d.layers()["active"] == []
            assert d.memory("1000:0180", length=2)["hex"] == "0000"
            assert point["breakpoint_id"] not in d._access_points


def test_layered_points_refuse_undeclared_edits_without_advancing(tmp_path):
    with machine(tmp_path, CODE.hex()) as project, start(project, tmp_path) as d:
        d.breakpoint("1000:0180", access="rw", view="layered")
        d.write_memory("1000:0101", "78", expected_hex="34")
        before = d.status()
        with pytest.raises(UnqualifiedBoundary, match="layer|modified"):
            d.step()
        assert d.status()["icount"] == before["icount"]
        assert d.registers()["ip"] == "0100"
