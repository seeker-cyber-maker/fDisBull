"""Cross-backend state formats must be refused before an emulator is contacted."""
import hashlib
import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest

from fdisbull.debugger import DebugSession
from fdisbull.qemu_dos_process import QemuDOSProcessSession


@pytest.mark.parametrize(("loader", "foreign_format", "message"), [
    *[(DebugSession.load_state, fmt, "QEMU native state cannot be loaded into DOSBox")
      for fmt in ("fdisbull-qemu-dos-process-qcow2-v2", "fdisbull-qemu-dos-workspace-qcow2-v1",
                  "fdisbull-qemu-dos-entry-qcow2-v1", "fdisbull-qemu-raw-qcow2-v1",
                  "fdisbull-qemu-native-1", "fdisbull-qemu-agi-state-1")],
    (QemuDOSProcessSession.load_state, "dosbox-x-native",
     "DOSBox native state cannot be loaded as a QEMU DOS process checkpoint"),
])
def test_load_refuses_foreign_state_before_contacting_an_emulator(loader, foreign_format, message):
    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE debug_runs (id INTEGER, version INTEGER);
            INSERT INTO debug_runs VALUES (1, 1);
            CREATE TABLE debug_artifacts (id TEXT, run INTEGER, kind TEXT, metadata TEXT,
                                          sha256 TEXT, data BLOB);
        """)
        data = b"independent checkpoint fixture"
        db.execute("INSERT INTO debug_artifacts VALUES (?, ?, ?, ?, ?, ?)", (
            "saved", 1, "state", json.dumps({"format": foreign_format}),
            hashlib.sha256(data).hexdigest(), data,
        ))
        # A foreign disk can be much larger than the current guest. Even
        # requesting its column would resolve an external target-store object.
        def authorize(op, table, column, *unused):
            if op == sqlite3.SQLITE_READ and table == "debug_artifacts" and column == "data":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        db.set_authorizer(authorize)
        history = {"valid": True}
        session = SimpleNamespace(project=SimpleNamespace(db=db), version={"id": 1},
            _cpu_delta_history=history,
            _cpu_delta_full_load=lambda: pytest.fail("started recovery for a foreign state"),
            call=lambda *args, **kwargs: pytest.fail("contacted the emulator"))
        before = db.total_changes
        with pytest.raises(ValueError, match=message):
            loader(session, "saved")
        assert history == {"valid": True}
        assert db.total_changes == before
        db.set_authorizer(None)
        assert db.execute("SELECT data FROM debug_artifacts").fetchone()[0] == data


def test_unrelated_dosbox_identity_is_rejected_before_fetching_the_object(tmp_path):
    from fdisbull.project import Project
    from support.qemu_checkpoint_io import deny_disk

    program = tmp_path / "AUTHORED.COM"
    program.write_bytes(bytes.fromhex("b8254ccd21"))
    with Project.create(tmp_path / "identity.fdb", program, image="com") as project:
        version = project.version()["id"]
        with project.transaction(True):
            project.db.execute("INSERT INTO debug_runs VALUES (?,?,?,?,?,?)",
                               ("run", version, "authored", None, "stopped", "{}"))
        meta = {"format": "dosbox-x-native", "dos_process_identity": {"sha256": "0" * 64, "psp": 0x814}}
        saved = project._debug_artifact("run", "native.sav", "state", b"another checkpoint", meta)
        session = SimpleNamespace(project=project, version={"id": version}, _cpu_delta_history={"valid": True},
            _cpu_delta_full_load=lambda: pytest.fail("invalidated the active history"))
        with deny_disk(session), pytest.raises(ValueError, match="does not match native state bytes"):
            DebugSession.load_state(session, saved["artifact"])
        assert session._cpu_delta_history == {"valid": True}


@pytest.mark.parametrize("replace", ["metadata", "run"])
def test_checked_payload_rejects_a_replaced_header_before_restore(replace):
    class ChangedHeader(sqlite3.Connection):
        selected = False

        def execute(self, sql, parameters=()):
            if sql.lstrip().upper().startswith("SELECT"):
                if self.selected:
                    if replace == "metadata":
                        super().execute("UPDATE debug_artifacts SET metadata=?",
                                        (json.dumps({"format":"fdisbull-qemu-dos-workspace-qcow2-v1"}),))
                    else:
                        super().execute("UPDATE debug_artifacts SET run=2")
                self.selected = True
            return super().execute(sql, parameters)

    with closing(sqlite3.connect(":memory:", factory=ChangedHeader)) as db:
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE debug_runs (id INTEGER, version INTEGER);
            INSERT INTO debug_runs VALUES (1, 1);
            CREATE TABLE debug_artifacts (id TEXT, run INTEGER, kind TEXT, metadata TEXT,
                                          sha256 TEXT, data BLOB);
        """)
        db.execute("INSERT INTO debug_runs VALUES (2, 1)")
        data = b"same native payload"
        db.execute("INSERT INTO debug_artifacts VALUES (?, ?, ?, ?, ?, ?)", (
            "saved", 1, "state", json.dumps({"format":"dosbox-x-native"}),
            hashlib.sha256(data).hexdigest(), data))
        session = SimpleNamespace(project=SimpleNamespace(db=db), version={"id": 1},
                                  call=lambda *args: pytest.fail("emulator contacted"))
        with pytest.raises(ValueError, match="State changed"):
            DebugSession.load_state(session, "saved")


@pytest.mark.parametrize("external", [False, True])
def test_native_payload_preserves_header_and_checks_hash(tmp_path, monkeypatch, external):
    from fdisbull.project import Project

    program = tmp_path / "TEST.COM"
    program.write_bytes(bytes.fromhex("b82a4ccd21"))
    with Project.create(tmp_path / "test.fdb", program, image="com") as project:
        version = project.version()["id"]
        with project.transaction(True):
            project.db.execute("INSERT INTO debug_runs VALUES (?,?,?,?,?,?)",
                               ("run", version, "authored", None, "stopped", "{}"))
        metadata = {"format":"dosbox-x-native"}
        if external:
            metadata["guard"] = {"expected_hex":"0001"}
        contents = b"local checkpoint"
        record = project._debug_artifact("run", "native.sav", "state", contents, metadata)
        events = []
        session = SimpleNamespace(project=project, version={"id":version},
                                  _cpu_delta_history={"valid": True},
                                  _cpu_delta_full_load=lambda: pytest.fail("started CPU recovery"),
                                  _event=lambda *args: events.append(args))
        # The native hash check must still run before any RPC is attempted.
        with project.transaction(True):
            project.db.execute("UPDATE debug_artifacts SET data=? WHERE id=?",
                               (b"changed", record["artifact"]))
        with pytest.raises(ValueError, match="Stored state hash mismatch"):
            DebugSession.load_state(session, record["artifact"])
        assert not events
        assert session._cpu_delta_history == {"valid": True}
        session._cpu_delta_history = None
        with project.transaction(True):
            project.db.execute("UPDATE debug_artifacts SET data=? WHERE id=?",
                               (contents, record["artifact"]))

        def restore(debug, checkpoint, *, cpu_recovery):
            assert debug is session and cpu_recovery is None
            assert checkpoint == dict(data=contents, metadata=metadata, sha256=record["sha256"])
            return {"loaded":True}

        monkeypatch.setattr(DebugSession, "_restore_native_checkpoint", restore)
        result = DebugSession.load_state(session, record["artifact"])
        assert result == {"artifact":record["artifact"], "loaded":True}
        assert events == [("load-state", result)]
