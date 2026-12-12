"""Native Rust-DOS Anchor Stones and isolated, guarded derivations."""

import json
import os

import pytest

from fdisbull.debugger import DebugProjectMixin
from fdisbull.project import Project
from fdisbull.rust_dos_checkpoints import state_info, validate_edits
from fdisbull.rust_dos_probe import RustDOSStateConflict


@pytest.mark.parametrize("change", [
    {"sp": {"expected": 1, "value": 2}},
    {"eax": {"expected": 1, "value": 2}, "ax": {"expected": 1, "value": 3}},
    {"eip": {"expected": 1, "value": 0x10000}},
    {"eax": {"expected": 1, "value": 2**32}},
    {"ax": {"value": 1}},
    {"ax": {"expected": 0, "value": 65536}},
])
def test_invalid_register_forks(change):
    with pytest.raises(ValueError):
        validate_edits([], change)


def test_rust_backend_rejects_foreign_state_before_launch(monkeypatch):
    project = DebugProjectMixin()
    monkeypatch.setattr(project, "debug_state_info", lambda artifact: {"metadata": {"format": "dosbox"}})
    monkeypatch.setattr(project, "debugger", lambda *a, **kw: pytest.fail("unexpected launch"))
    with pytest.raises(ValueError, match="Rust-DOS native checkpoint"):
        project.debug_fork_state("state", "emulator", ".", backend="rust-dos",
                                 registers={"ax": {"expected": 0, "value": 1}})


def test_slot_envelope_and_profile():
    header = json.dumps({"version": "1.10.0", "program": "TEST.COM"}).encode()
    data = b"RDOSSTAT\x01\x00" + len(header).to_bytes(4, "little") + header + bytes(4) + b"payload"
    row = {"id": "test", "version": 1, "sha256": "test"}
    meta = {"backend": "rust-dos", "runtime_profile": "rust-dos-debug-v1"}
    info = state_info(row, data, meta)
    assert info["header"]["program"] == "TEST.COM"
    assert info["compressed_state_bytes"] == 7 and not info["disk_restore"]
    with pytest.raises(ValueError, match="profile"):
        state_info(row, data, {**meta, "deterministic": True})
    with pytest.raises(ValueError, match="Truncated"):
        state_info(row, data[:-7], meta)
    with pytest.raises(ValueError, match="Rust-DOS"):
        state_info(row, b"PK\x03\x04", meta)


native = pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")


def source(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "FORK.COM"
    # MOV AX,1234h, self-loop, two data bytes
    binary.write_bytes(bytes.fromhex("b83412 ebfe 0708"))
    return binary


@native
@pytest.mark.parametrize("deterministic", [False, True])
@pytest.mark.parametrize("real_mode", [False, True])
def test_native_fork_after_restart(tmp_path, deterministic, real_mode):
    executable = os.environ["RUST_DOS_BIN"]
    binary = source(tmp_path)
    database = tmp_path / "test.fdb"
    options = {"backend": "rust-dos", "deterministic": deterministic, "real_mode": real_mode}
    with Project.create(database, binary, image="com") as project:
        with project.debugger(executable, binary.parent, **options) as debug:
            debug.step()
            addr = {"space": "segmented", "segment": debug.registers()["cs"], "offset": "0105"}
            parent = debug.save_anchor_stone()
    with Project(database) as project:
        info = project.debug_state_info(parent["artifact"])
        assert info == project.debug_anchor_stone_info(parent["artifact"])
        assert info["deterministic"] is deterministic and info["header"]["program"] == "FORK.COM"
        assert info["real_mode"] is real_mode
        if real_mode:
            with project.debugger(executable, binary.parent, backend="rust-dos", deterministic=deterministic) as other:
                with pytest.raises(ValueError, match="runtime_profile"):
                    other.load_state(parent["artifact"])
                assert other.registers()["ip"] == "0100"
        child = project.debug_fork_state(
            parent["artifact"], executable, binary.parent,
            backend="rust-dos" if deterministic else None,
            memory=[{"address": addr, "expected_hex": "0708", "data_hex": "abcd"}],
            registers={"ax": {"expected": "1234", "value": "ABCD"}})
        assert child["metadata"]["deterministic"] is deterministic
        assert child["metadata"]["real_mode"] is real_mode
        assert child["sha256"] != parent["sha256"]
    with Project(database) as project:
        assert project.debug_anchor_stone_info(parent["artifact"]) == info
        derivation = project.debug_state_info(child["artifact"])["metadata"]["derivation"]
        assert derivation["parent_sha256"] == parent["sha256"]
        assert derivation["parent_artifact"] == parent["artifact"]
        assert not derivation["guest_execution_during_edits"]
        assert derivation["edits"]["memory"][0]["after_hex"] == "abcd"
        assert derivation["edits"]["registers"] == [
            {"register": "ax", "before": "0x1234", "after": "0xabcd", "verified": True}]
        with project.debugger(executable, binary.parent, **options) as debug:
            for state, memory, ax in [(child, "abcd", "ABCD"), (parent, "0708", "1234")]:
                debug.load_anchor_stone(state["artifact"])
                assert debug.memory(addr, length=2)["hex"] == memory
                assert debug.registers()["ax"].upper() == ax
                assert debug.registers()["ip"] == "0103"
        assert binary.read_bytes() == bytes.fromhex("b83412 ebfe 0708")


@native
def test_native_fork_refusals_preserve_parent(tmp_path):
    executable = os.environ["RUST_DOS_BIN"]
    binary = source(tmp_path)
    with Project.create(tmp_path / "test.fdb", binary, image="com") as project:
        with project.debugger(executable, binary.parent, backend="rust-dos") as debug:
            parent = debug.save_anchor_stone()
            segment = debug.registers()["cs"]
        addr = {"space": "segmented", "segment": segment, "offset": "0105"}
        edit = {"address": addr, "expected_hex": "0708", "data_hex": "1111"}
        alias = {"space": "linear", "offset": hex(int(segment, 16) * 16 + 0x105)}

        def fork(**kwargs):
            project.debug_fork_state(parent["artifact"], executable, binary.parent, **kwargs)

        with pytest.raises(ValueError, match="rust-dos backend"):
            fork(memory=[edit], backend="dosbox")
        with pytest.raises(ValueError, match="expected bytes mismatch"):
            fork(memory=[{**edit, "expected_hex": "FFFF"}])
        with pytest.raises(ValueError, match="overlap"):
            fork(memory=[edit, {**edit, "address": alias}])
        with pytest.raises(ValueError, match="expected value mismatch"):
            fork(memory=[edit], registers={"ax": {"expected": "ffff", "value": "0000"}})
        changed = binary.parent / "EXTRA.DAT"
        changed.write_bytes(b"new")
        with pytest.raises(RustDOSStateConflict):
            fork(memory=[edit])
        assert changed.read_bytes() == b"new"
        assert not project._live_debuggers
        assert [r["id"] for r in project.debug_artifacts()["artifacts"]] == [parent["artifact"]]
        assert project.debug_state_info(parent["artifact"])["sha256"] == parent["sha256"]


@native
def test_native_fork_dos_register_widths(tmp_path):
    executable = os.environ["RUST_DOS_BIN"]
    binary = source(tmp_path)
    with Project.create(tmp_path / "wide.fdb", binary, image="com") as project:
        with project.debugger(executable, binary.parent, backend="rust-dos") as debug:
            before = debug.registers()
            parent = debug.save_state()
        changes = dict(eax=0x12345678, ebp=0x10303020, flags=int(before["flags"], 16) ^ 1,
                       ds=int(before["ds"], 16)+1, eip=0x103)
        child = project.debug_fork_state(parent["artifact"], executable, binary.parent,
            registers={key: dict(expected=int(before[key], 16), value=hex(v)) for key, v in changes.items()})
        with project.debugger(executable, binary.parent, backend="rust-dos") as debug:
            debug.load_state(child["artifact"])
            restored = debug.registers()
            for key, value in changes.items():
                assert int(restored[key], 16) == value
            debug.write_registers({"ax": dict(expected="5678", value="4321")})
            assert debug.registers()["eax"] == "12344321"
            debug.load_state(parent["artifact"])
            assert debug.registers()["ip"] == "0100"
