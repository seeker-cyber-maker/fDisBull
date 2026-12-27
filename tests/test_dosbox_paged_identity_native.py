"""The original DOS process must still own the state under private guest paging."""
import hashlib
import json
import os
from pathlib import Path

import pytest

from fdisbull.dosbox_rpc import DebuggerError
from fdisbull.project import Project
from test_protected_mode_native import assemble_fixture, FIXTURE_SHA256


@pytest.mark.parametrize("matching", [True, False], ids=["same-program", "wrong-psp"])
def test_new_process_restores_only_its_paged_dos_state(tmp_path, matching, record_property):
    if os.environ.get("FDISBULL_REQUIRE_DOSBOX_PAGED_IDENTITY") != "1":
        pytest.skip("Select the DOSBox-X layers build with physical DOS identity checks")
    backend = Path(os.environ["FDISBULL_DOSBOX"]).expanduser().resolve(strict=True)
    assert backend.is_file() and os.access(backend, os.X_OK)
    game = tmp_path / "game"
    game.mkdir()
    binary = assemble_fixture(game)
    database = tmp_path / "protected.fdb"
    with Project.create(database, binary, image="com") as project:
        project.analyze(start="1000:0500", max_instructions=1)
        with project.debugger(backend, game, backend="dosbox") as debug:
            writer = debug.rpc.process
            psp = int(debug.registers()["segments"]["cs"], 16)
            debug.run(guest_ms=150, timeout_ms=5000)
            registers = debug.registers()
            assert registers["cpu_mode"] == "protected" and registers["address_context"]["paging_enabled"]
            assert registers["project_address"] is None
            saved = debug.save_state("paged.sav")
            row = project.db.execute("SELECT data,metadata FROM debug_artifacts WHERE id=?",
                                     (saved["artifact"],)).fetchone()
            metadata = json.loads(row["metadata"])
            identity = metadata["dos_process_identity"]
            assert identity == {"psp": psp, "sha256": saved["sha256"]}
            assert hashlib.sha256(bytes(row["data"])).hexdigest() == saved["sha256"]
            checkpoint = saved
            if not matching:
                # Retain a byte-identical, separate test record with the wrong PSP.
                # Never alter the original checkpoint or any guest memory.
                other = dict(metadata, dos_process_identity=dict(identity, psp=psp + 1))
                checkpoint = project._debug_artifact(saved["run"], "other.sav", "state",
                                                     bytes(row["data"]), other)
    assert writer.poll() == 0

    with Project(database) as project, project.debugger(backend, game, backend="dosbox") as other:
        reader = other.rpc.process
        assert other.run_id != saved["run"] and other.registers()["cpu_mode"] == "real"
        stop = other.breakpoint("1000:0500")
        if matching:
            restored = other.load_state(checkpoint["artifact"])
            assert restored["dos_process_identity_bound"] is True
            actual = restored["registers"]
            for key in ("address_context", "general", "segments", "instruction_pointer", "flags", "cpu_mode"):
                assert actual[key] == registers[key]
            assert actual["project_address"] is None
            # Only the authored PMMOUSE control byte moves the fixture out of its wait.
            other.bind_runtime_memory("stage", psp * 16 + 0x600, space="physical", length=16,
                                      expected_hex="01", provenance="PMMOUSE stage after cold restore")
            other.write_runtime_memory("stage", "01", offset=1, expected_hex="00")
            returned = other.run(timeout_ms=5000)
            assert returned["outcome"] == "breakpoint"
            assert returned["session"]["stop_reason"]["breakpoint_id"] == stop["breakpoint_id"]
            end = other.registers()
            assert end["cpu_mode"] == "real" and int(end["ip"], 16) == 0x500
        else:
            with pytest.raises(DebuggerError, match="Restored DOS PSP identity is invalid"):
                other.load_state(checkpoint["artifact"])
            assert other.closed and reader.poll() is not None
        unchanged = project.db.execute("SELECT data,metadata FROM debug_artifacts WHERE id=?",
                                       (saved["artifact"],)).fetchone()
        assert bytes(unchanged["data"]) == bytes(row["data"]) and unchanged["metadata"] == row["metadata"]
    assert reader.poll() is not None
    assert hashlib.sha256(binary.read_bytes()).hexdigest() == FIXTURE_SHA256
    record_property("fixture_sha256", FIXTURE_SHA256)
    record_property("dosbox_sha256", hashlib.sha256(backend.read_bytes()).hexdigest())
    record_property("checkpoint_sha256", saved["sha256"])
    record_property("identity_bound", matching)
