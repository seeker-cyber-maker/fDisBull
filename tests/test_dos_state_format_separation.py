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
    (DebugSession.load_state, "fdisbull-qemu-dos-process-qcow2-v2",
     "QEMU native state cannot be loaded into DOSBox"),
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
        session = SimpleNamespace(project=SimpleNamespace(db=db), version={"id": 1})
        with pytest.raises(ValueError, match=message):
            loader(session, "saved")
