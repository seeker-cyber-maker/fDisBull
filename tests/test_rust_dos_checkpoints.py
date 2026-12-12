"""Mounted files stay on disk across Rust-DOS machine restores."""

import os
from types import SimpleNamespace

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_checkpoints import RustDOSCheckpointsMixin
from fdisbull.rust_dos_probe import RustDOSProbe, RustDOSProbeError, RustDOSStateConflict


def test_unsupported_file_check_cannot_report_success(tmp_path):
    session = RustDOSCheckpointsMixin()
    session.game_dir = tmp_path
    session.probe = SimpleNamespace(save_state=lambda path: {"saved": str(path)})
    with pytest.raises(RustDOSProbeError, match="lacks a file record"):
        session.save_state()
    session._mouse_leases = {"left": 1}
    with pytest.raises(ValueError, match="mouse"):
        session.save_state()
    probe = SimpleNamespace(_json_request=lambda *args, **kw: {"loaded": "s", "unchecked": ["C"]})
    with pytest.raises(RustDOSProbeError, match="checked checkpoint"):
        RustDOSProbe.load_state(probe, "s")


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
def test_native_file_drift_refused_without_mutation(tmp_path):
    game = tmp_path / "game"
    slot = game / "DATA" / "SLOT.SAV"
    slot.parent.mkdir(parents=True)
    slot.write_bytes(b"one")
    binary = game / "Long test name.COM"
    binary.write_bytes(b"\x90\xeb\xfd")
    with Project.create(tmp_path / "test.fdb", binary, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos") as session:
            state = session.save_state()
            assert state["metadata"]["check_files"] is True
            assert state["metadata"]["mounted_files"]["files_recorded"] >= 4
            session.step()
            epoch = session._runtime_epoch
            for change in ("modified", "missing", "new"):
                if change == "modified":
                    slot.write_bytes(b"two")
                elif change == "missing":
                    slot.unlink()
                else:
                    slot.write_bytes(b"one")
                    (game / "OTHER").write_bytes(b"+")
                with pytest.raises(RustDOSStateConflict, match="unchanged.*drive C"):
                    session.load_state(state["artifact"])
                assert session.registers()["ip"] == "0101"
                assert session._runtime_epoch == epoch
                if change == "missing":
                    assert not slot.exists()
                elif change == "modified":
                    assert slot.read_bytes() == b"two"
            assert (game / "OTHER").read_bytes() == b"+"
            (game / "OTHER").unlink()
            result = session.load_state(state["artifact"])
            assert result["check_files"] is True and result["disk_restore"] is False
            assert session._runtime_epoch != epoch
            assert session.registers()["ip"] == "0100"
            assert slot.read_bytes() == b"one"
