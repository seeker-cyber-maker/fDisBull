"""Observe and replay authored flat32 calls in a real relocated LE program."""
import os
import struct

import pytest

from fdisbull.project import Project
from fdisbull.z_controller import ZController
from test_rust_dos_le_synthetic import CODE, DATA, _entry_selector, _image
from test_z_rust_near_live import VERBS, capture, cpu, elapsed, ok, read


def _counter(*, dpmi=False):
    # EDI = counter. Move ESP above the data so the borrowed stack window
    # cannot cover any counter bytes. The second call uses the first return value.
    caller = bytes.fromhex(
        "55 89e5 bf 00000000 5d 81c4 00200000 b8 03000000"
        " e8 27000000 90 e8 21000000 ebfe"
    )
    # Store AL at counter+1, add AL to the counter, return the new sum.
    # Record the sum, relocated pointer and invocation count in three dwords.
    add = bytes.fromhex("55 89e5 be 00000000 8806 0007 0fb607 5d 894704 897708 ff470c c3")
    return _image(caller, add, dpmi=dpmi)


@pytest.mark.parametrize("deterministic", [False, True])
def test_le_near_calls(tmp_path, deterministic):
    _near_calls(tmp_path, deterministic, dpmi=False)


@pytest.mark.parametrize("deterministic", [False, True])
def test_le_near_calls_dpmi(tmp_path, deterministic):
    _near_calls(tmp_path, deterministic, dpmi=True)


def _near_calls(tmp_path, deterministic, *, dpmi):
    executable = os.environ.get("FDISBULL_NATIVE_RUST_DOS_BIN")
    if not executable:
        pytest.skip("requires FDISBULL_NATIVE_RUST_DOS_BIN")
    game = tmp_path / "game"
    game.mkdir()
    path = game / "SUM.EXE"
    original = _counter(dpmi=dpmi)
    path.write_bytes(original)
    db = tmp_path / "sum.fdb"
    with Project.create(db, path, image="le") as project:
        project.analyze()
    actions = tmp_path / "actions.py"
    actions.write_text("ACTIONS = {}\n")
    options = dict(backend="rust-dos", real_mode=not dpmi, native_extensions=True, deterministic=deterministic)
    profile = "fixed" if deterministic else "ordinary"
    with ZController.open(db, executable, game, actions, debugger_options=options) as z:
        d = z.ctx.d
        assert VERBS <= ok(z, "list")["builtins"].keys()
        assert d.status()["cpu_mode"] == ("v86" if dpmi else "real")
        entry = d.le_entry(guest_ms=250, slice_ms=50)
        assert entry["placement"]["entry"] == dict(project_address="0x10000", runtime_address=hex(CODE))
        selector = _entry_selector(entry, dpmi)
        evidence = entry["placement"]["evidence"]
        assert evidence["fixups_checked"] == 2
        assert evidence["fixups_different"] == evidence["code_bytes_different"] == 0
        assert d.step(6, timeout_ms=10000)["steps"] == 6
        site, callee = CODE + 20, CODE + 64
        assert d.registers()["project_address"] == "0x10014"

        def counter(total, last, calls):
            # Compare Z call(memory.read) in guest RAM with LE project memory.
            record = (total, DATA + 1, calls) if calls else (0, 0, 0)
            expected = struct.pack("<BB2xIII", total, last, *record)
            assert read(z, DATA, 16) == expected
            assert d.memory(0x20000, length=16)["hex"] == expected.hex()

        counter(16, 0, 0)
        signature = bytes.fromhex("55 89e5 be 01002400 8806 0007 0fb607 5d")
        assert read(z, callee, 16) == signature
        assert d.memory(0x10040, length=16)["hex"] == signature.hex()
        before = cpu(z)
        with elapsed(z, profile, 11):
            direct = ok(z, "invoke-native", entry=callee, boundary=site, code_selector=selector,
                        expected_hex=signature.hex(), args={"EAX": 7})
        assert int(direct["returned_eax"], 16) == 23 and not direct["code_patched"]
        assert direct["stack_restored"] and direct["registers_restored"] and cpu(z) == before
        counter(23, 7, 1)

        observe = dict(code_selector=selector, argument_registers=["eax", "edi"], argument_bytes=16,
                       guest_ms=200, timeout_ms=45000)
        with elapsed(z, profile, 12):
            saved = ok(z, "capture-native-call", name="add", callsite=site, **observe)
        capture(saved, profile, site, callee, 26, 12)
        assert [a["value"] for a in saved["arguments"]] == [3, DATA]
        assert saved["signature_hex"] == signature.hex()
        assert d.registers()["project_address"] == "0x10019"
        counter(26, 3, 2)
        interrupted = cpu(z)
        with elapsed(z, profile, 12):
            replay = ok(z, "invoke-captured-call", name="add", args={"eax": 4},
                        guest_ms=200, timeout_ms=45000)
        assert int(replay["returned_eax"], 16) == 30
        assert replay["cpu_restored"] and replay["stack_window_restored"] and cpu(z) == interrupted
        counter(30, 4, 3)

        watch = "native-capture-watch"
        armed = ok(z, watch, op="arm", name="second", callsites=[site, site + 6], **observe)
        assert armed["phase"] == "armed" and len(armed["breakpoints"]) == 2
        ok(z, "run", guest_ms=80, fast_forward=False, stop_on_hook=True)
        hit = ok(z, watch, op="status")
        assert hit["candidate_hit"] and hit["hit_callsite"] == site + 6
        assert d.registers()["project_address"] == "0x1001a"
        finished = ok(z, watch, op="finish")
        assert finished["watch"]["phase"] == "finished" and not finished["watch"]["breakpoints"]
        second = finished["capture"]
        capture(second, profile, site + 6, callee, 56, 12)
        assert [a["value"] for a in second["arguments"]] == [26, DATA]
        returned = d.registers()
        assert int(returned["instruction_pointer"], 16) == site + 11
        assert returned["project_address"] == "0x1001f"
        counter(56, 26, 4)
        assert not d._native_control_ids()
    assert path.read_bytes() == original
    with Project(db) as project:
        events = project.debug_events(d.run_id)["events"]
        close, = (event["evidence"] for event in events if event["operation"] == "close")
        assert close["process_reaped"] is True
