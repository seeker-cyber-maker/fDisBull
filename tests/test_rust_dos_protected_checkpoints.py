"""Native protected CPU state across saves, restores and fresh processes."""

import base64
from copy import deepcopy
import os

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_checkpoints import _protected_cpu
from fdisbull.rust_dos_probe import RustDOSProbeError
from test_rust_dos_transfer import PROTECTED_LOOP, _paged_probe


LIVE = pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires stock Rust-DOS")
PAGED = pytest.mark.skipif(not (os.environ.get("FDISBULL_AS") and os.environ.get("FDISBULL_LD")),
                           reason="optional authored paged COM requires selected GNU x86 tools")


def _high_loop():
    # Plant INC EAX / JMP -3 above 64 KiB in the COM allocation. At the
    # original flat entry replace the loop with MOV EAX,18000h / JMP EAX.
    plant = bytes.fromhex("b80018 8ec0 2666c706000040ebfd90")
    setup = plant + PROTECTED_LOOP[:0x40].rstrip(b"\0")
    assert len(setup) <= 0x40
    return setup.ljust(0x40, b"\0") + bytes.fromhex("b800800100 ffe0") + PROTECTED_LOOP[0x47:]


def _launch(project, game, *, deterministic=True):
    return project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos",
                            deterministic=deterministic, real_mode=True)


def _scratch(d, address):
    raw = d.probe.memory(address, length=1)
    assert raw["state_seq"] == d.probe.status()["state_seq"]
    return base64.b64decode(raw["base64"], validate=True)


def _cpu(d):
    # Independent comparison of all native CPU values across processes.
    return {k: v for k, v in d.probe.registers().items() if k not in ("req", "state_seq", "stop_seq")}


@LIVE
@pytest.mark.parametrize("kind", ["ordinary", "high", "clock", "pe", pytest.param("paged", marks=PAGED)])
def test_complete_protected_restore_and_resume(tmp_path, kind):
    game = tmp_path / "game"
    game.mkdir()
    if kind == "paged":
        from test_protected_mode_native import assemble_fixture
        binary = assemble_fixture(game)
    else:
        binary = game / "PM.COM"
        binary.write_bytes(_high_loop() if kind == "high" else PROTECTED_LOOP)
    db = tmp_path / "pm.fdb"
    with Project.create(db, binary, image="com") as p:
        with _launch(p, game, deterministic=kind != "clock") as d:
            entry = d.save_state()
            if kind == "pe":
                d.step(12)  # PE set, immediately before the width-changing far jump.
            else:
                d.run(guest_ms=100, timeout_ms=6000)
            status = d.probe.status()
            raw = _cpu(d)
            assert status["cpu_mode"] == "protected"
            saved = d.save_anchor_stone()
            cpu = saved["metadata"]["protected_cpu"]
            assert "project_address" not in cpu and cpu["cpu_mode"] == "protected"
            assert cpu["registers"]["eip"] == int(raw["eip"], 16)
            assert cpu["guest_ns"] == status["activity"]["emulated_ns"]
            assert cpu["system"]["code32"] is (kind != "pe")
            assert cpu["paging_enabled"] is (kind == "paged")
            assert cpu["system"]["cr3"] == int(raw["system"]["cr3"], 16)
            if kind == "high":
                assert cpu["cs_ip"] in ("0008:00018000", "0008:00018001")
            # This is a checked physical probe edit of authored scratch RAM.
            # The DOS-addressed live edit API remains separate.
            address = f"0x{d.runtime_load * 16 + 0x608:05x}"
            assert _scratch(d, address) == b"\0"
            changed = d.probe.write_memory(address, "5a", expected_hex="00", state_seq=status["state_seq"])
            assert changed["written"] == 1 and _scratch(d, address) == b"Z"
            assert d.load_anchor_stone(saved["artifact"])["protected_cpu_readback"] == "matched"
            assert _scratch(d, address) == b"\0" and _cpu(d) == raw
            d.load_state(entry["artifact"])
            assert d.probe.status()["cpu_mode"] == "real"

    with Project(db) as reopened:
        assert reopened.debug_anchor_stone_info(saved["artifact"])["metadata"]["protected_cpu"] == cpu
        with _launch(reopened, game, deterministic=kind != "clock") as fresh:
            assert fresh.probe.status()["cpu_mode"] == "real"
            loaded = fresh.load_anchor_stone(saved["artifact"])
            assert loaded["protected_cpu_readback"] == "matched" and loaded["protected_cpu"] == cpu
            assert _cpu(fresh) == raw and _scratch(fresh, address) == b"\0"
            fresh.run(guest_ms=10, timeout_ms=5000)
            later = fresh.probe.status()
            assert later["icount"] > status["icount"] and later["cpu_mode"] == "protected"
            assert fresh.probe.registers()["system"]["code32"]


@LIVE
def test_protected_cpu_binding_and_legacy_restore(tmp_path, monkeypatch):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "PM.COM"
    binary.write_bytes(PROTECTED_LOOP)
    with Project.create(tmp_path / "binding.fdb", binary, image="com") as p:
        with _launch(p, game) as d:
            d.run(guest_ms=100)
            checkpoint = d._capture_native_checkpoint()
            with monkeypatch.context() as patch:
                patch.setattr(d.probe, "load_state", lambda *a, **kw: pytest.fail("unexpected native load"))
                for change in ("layer_binding", "protected_cpu", "alter", "layers"):
                    altered = deepcopy(checkpoint)
                    metadata = altered["metadata"]
                    if change == "alter":
                        metadata["protected_cpu"]["system"]["gdtr"]["base"] += 1
                    elif change == "layers":
                        metadata["layer_state"] = dict(active=[], ram_base={}, ram_applied={})
                    else:
                        del metadata[change]
                    with pytest.raises(ValueError, match="binding"):
                        d._restore_native_checkpoint(altered)
            legacy = deepcopy(checkpoint)
            del legacy["metadata"]["protected_cpu"]
            legacy["metadata"]["layer_binding"] = d._layer_binding(checkpoint["sha256"], [])
            assert d._restore_native_checkpoint(legacy)["protected_cpu_readback"] == "legacy-unverified"

            registers = d.probe.registers

            def drift():
                raw = registers()
                raw["system"]["cr3"] = "0000A000"
                return raw

            monkeypatch.setattr(d.probe, "registers", drift)
            with pytest.raises(RustDOSProbeError, match="CPU readback mismatch"):
                d._restore_native_checkpoint(checkpoint)
            assert d.closed and d.probe.returncode == 0


@pytest.mark.parametrize("change", ["selector", "width", "mode", "ip", "clock", "stop", "drift"])
def test_inconsistent_native_protected_observations_are_refused(change):
    probe = _paged_probe("protected")
    receipt = dict(state_seq=7, stop_seq=5, header=dict(emulated_ns=1234567))
    if change == "selector":
        probe.raw["system"]["segments"]["cs"]["selector"] = "0010"
    elif change == "width":
        probe.raw["system"]["code32"] = False
    elif change == "mode":
        probe.raw["system"]["mode"] = "real"
    elif change == "ip":
        probe.initial["cs_ip"] = "0008:0100"
    elif change == "clock":
        receipt["header"]["emulated_ns"] += 1
    elif change == "stop":
        receipt["stop_seq"] += 1
    elif change == "drift":
        probe.final["icount"] += 1
    with pytest.raises(RustDOSProbeError):
        _protected_cpu(probe, receipt)


@LIVE
def test_dos_ram_layer_cannot_be_saved_as_a_protected_checkpoint(tmp_path, monkeypatch):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "PM.COM"
    binary.write_bytes(PROTECTED_LOOP)
    with Project.create(tmp_path / "layer.fdb", binary, image="com") as p:
        with _launch(p, game) as d:
            d.layer_patch("padding", "1000:014f", expected_hex="00", data_hex="aa")
            d.run(guest_ms=100)
            assert d.probe.status()["cpu_mode"] == "protected"
            monkeypatch.setattr(d.probe, "save_state", lambda *a, **kw: pytest.fail("unexpected native save"))
            with pytest.raises(ValueError, match="real|layer"):
                d.save_state()
            assert not d.closed
