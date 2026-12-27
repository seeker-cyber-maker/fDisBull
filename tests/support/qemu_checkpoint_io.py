"""Observe reads of externally stored checkpoint data in real project tests."""
from contextlib import contextmanager
import sqlite3

from fdisbull.target_storage import reference


@contextmanager
def deny_disk(s):
    db = s.project.db
    before = db.total_changes

    def authorize(op, table, column, *unused):
        if op == sqlite3.SQLITE_READ and table == 'debug_artifacts' and column == 'data':
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    db.set_authorizer(authorize)
    try:
        yield
    finally:
        db.set_authorizer(None)
    assert db.total_changes == before


@contextmanager
def disk_trace(s, monkeypatch):
    db = s.project.db
    get = db.store.get
    reads, sql = [], []

    def observe(value):
        ref = reference(value)
        if ref and ref['encoding'] == 'bytes':
            reads.append(ref['sha256'])
        return get(value)

    monkeypatch.setattr(db.store, 'get', observe)
    db.set_trace_callback(sql.append)
    try:
        yield reads, sql
    finally:
        db.set_trace_callback(None)
