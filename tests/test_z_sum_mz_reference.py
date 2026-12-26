"""DOSBox-X runs the same real-start SUM.EXE as the Rust-DOS LE tests.

Open the original MZ view. The authored loader relocates both LE objects,
so all observations here use guest addresses, without an LE debugger map.
"""
import hashlib
import os
import struct

import pytest

from fdisbull.project import Project
from fdisbull.z_controller import ZController
from native_fixture import prepare_native_fixture
from test_rust_dos_le_synthetic import CODE, DATA
from test_z_rust_le_near import _counter
from test_z_rust_near_live import VERBS, _entry_checkpoint, capture, cpu, ok, read, step


@pytest.mark.parametrize("natural", [False, True], ids=["replay", "breakpoint"])
def test_sum_mz_reference(tmp_path, natural):
    executable = os.environ.get("FDISBULL_DOSBOX")
    if not executable:
        pytest.skip("requires FDISBULL_DOSBOX")
    game = tmp_path / "game"
    game.mkdir()
    path = game / "SUM.EXE"
    original = _counter()
    path.write_bytes(original)
    actions = tmp_path / "actions.py"
    actions.write_text("ACTIONS = {}\n")

    # Only a pending VGA change at entry permits another launch.
    for attempt in range(3):
        db = tmp_path / f"sum-{attempt}.fdb"
        with Project.create(db, path, image="mz") as project:
            assert project.meta["format"] == "MZ"
            project.analyze()
        with ZController.open(db, executable, game, actions, debugger_options={"backend": "dosbox"}) as z:
            d = z.ctx.d
            prepare_native_fixture(d)
            boot = d.registers()
            assert boot["cpu_mode"] == "real" and int(boot["instruction_pointer"], 16) == 0x11A0
            assert read(z, d.runtime_base, len(original) - 64) == original[64:]
            startup = _entry_checkpoint(z, boot)
            if startup is not None:
                try:
                    _exercise(z, original, natural)
                finally:
                    # The protected guest loops. Return to DOS for shutdown.
                    reset = ok(z, "session-restore", slot="startup")
                    assert reset["run"] == startup["run"] == d.run_id
                    assert reset["sha256"] == startup["sha256"]
                    restored = d.registers()
                    for field in ("cpu_mode", "instruction_pointer", "general", "segments"):
                        assert restored[field] == boot[field]
        assert path.read_bytes() == original and d.rpc.process.returncode == 0
        with Project(db) as project:
            run, = project.debug_runs()["runs"]
            assert run["ended"] and run["id"] == d.run_id
            assert run["metadata"]["source_sha256"] == hashlib.sha256(original).hexdigest()
            events = project.debug_events(d.run_id)["events"]
            close, = (e["evidence"] for e in events if e["operation"] == "close")
            assert close["process_reaped"] and close["state"] == run["state"] == "exited"
            assert close["stop_reason"] == {"kind": "program_exit"}
        if startup is not None:
            return
    pytest.fail("DOSBox-X refused all three real-mode entry checkpoints")


def _exercise(z, original, natural):
    d = z.ctx.d
    assert VERBS <= ok(z, "list")["builtins"].keys()
    # Step into REP MOVSD and stop before the first relocated instruction.
    for _ in range(150):
        if step(d) == CODE:
            break
    regs = d.registers()
    assert regs["cpu_mode"] == "protected" and int(regs["instruction_pointer"], 16) == CODE
    assert [int(regs["segments"][k], 16) for k in ("cs", "ss", "ds", "es")] == [8, 16, 16, 16]
    assert int(regs["general"]["esp"], 16) == DATA + 64
    code = bytearray(original[416:544])
    for offset, address in [(4, DATA), (68, DATA + 1)]:
        assert code[offset:offset + 4] == bytes(4)
        struct.pack_into("<I", code, offset, address)
    site, callee = CODE + 20, CODE + 64
    signature = code[64:80].hex()
    observe = dict(code_selector=8, argument_registers=["eax", "edi"], argument_bytes=16,
                   guest_ms=200, timeout_ms=45000)

    def check(ip, eax, total, last, count):
        regs = d.registers()
        assert int(regs["instruction_pointer"], 16) == ip
        assert int(regs["general"]["eax"], 16) == eax
        assert read(z, CODE, 128) == code
        record = (total, DATA + 1, count) if count else (0, 0, 0)
        assert read(z, DATA, 16) == struct.pack("<BB2xIII", total, last, *record)

    check(CODE, CODE, 16, 0, 0)
    if not natural:
        for _ in range(6):
            step(d)
        check(site, 3, 16, 0, 0)
        before = cpu(z)
        direct = ok(z, "invoke-native", entry=callee, boundary=site, code_selector=8,
                    expected_hex=signature, args={"EAX": 7})
        assert int(direct["returned_eax"], 16) == 23 and direct["code_restored"]
        assert direct["stack_restored"] and direct["registers_restored"] and cpu(z) == before
        check(site, 3, 23, 7, 1)

        saved = ok(z, "capture-native-call", name="add", callsite=site, **observe)
        capture(saved, "dosbox", site, callee, 26, 12)
        assert saved["signature_hex"] == signature
        assert [a["value"] for a in saved["arguments"]] == [3, DATA]
        check(site + 5, 26, 26, 3, 2)
        interrupted = cpu(z)
        replay = ok(z, "invoke-captured-call", name="add", args={"eax": 4},
                    guest_ms=200, timeout_ms=45000)
        assert int(replay["returned_eax"], 16) == 30 and replay["temporary_code_restored"]
        assert replay["cpu_restored"] and replay["stack_window_restored"] and cpu(z) == interrupted
        check(site + 5, 26, 30, 4, 3)
        # Replay leaves a breakpoint stop. Step the original NOP so the
        # watch can start at the second call with a fresh step stop.
        assert code[25] == 0x90 and step(d) == site + 6

    watch = "native-capture-watch"
    sites = [site + 6] if natural else [site, site + 6]
    assert d.call("breakpoints.list")["breakpoints"] == []
    armed = ok(z, watch, op="arm", name="second", callsites=sites, **observe)
    assert armed["phase"] == "armed" and len(armed["breakpoints"]) == len(sites)
    active = d.call("breakpoints.list")["breakpoints"]
    assert {b["breakpoint_id"] for b in active} == {b["breakpoint_id"] for b in armed["breakpoints"]}
    assert {int(b["address"]["offset"], 16) for b in active} == set(sites)
    if natural:
        assert not armed["candidate_hit"]
        ok(z, "run", guest_ms=80, timeout_ms=30000, fast_forward=False, stop_on_hook=True)
    hit = ok(z, watch, op="status")
    assert hit["candidate_hit"] and hit["hit_callsite"] == site + 6
    stop = hit["current"]["stop"]
    if natural:
        assert stop["kind"] == "breakpoint"
        assert stop["breakpoint_id"] == armed["breakpoints"][0]["breakpoint_id"]
        check(site + 6, 19, 19, 3, 1)
    else:
        assert stop["kind"] == "step"
    finished = ok(z, watch, op="finish")
    assert finished["watch"]["phase"] == "finished" and not finished["watch"]["breakpoints"]
    assert d.call("breakpoints.list")["breakpoints"] == []
    second = finished["capture"]
    arg, total, count = (19, 38, 2) if natural else (26, 56, 4)
    capture(second, "dosbox", site + 6, callee, total, 12)
    assert [a["value"] for a in second["arguments"]] == [arg, DATA]
    check(site + 11, total, total, arg, count)
