"""AGI slice identities and persistence in a standalone DotBox control store."""

import json
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from threading import Barrier

import pytest
from test_agi_links import decoded_pickup

from dotbox.agi_slice import build_slice, encode_slice, load_slice, save_slice
from dotbox.store import ControlStore


@pytest.fixture
def source_and_slice(tmp_path):
    program = tmp_path / "PLAY.COM"
    program.write_bytes(bytes.fromhex("b8004ccd21"))
    logic = decoded_pickup(tmp_path / "game")
    doc = build_slice(
        logic, program_sha256=sha256(program.read_bytes()).hexdigest(), room=9
    )
    assert len(doc["actions"]) == 1
    return program, doc


def legacy_revision(raw):
    return "zslice-" + sha256(raw).hexdigest() + ".json"


def test_reopen_reuse_and_import_preserve_the_legacy_bytes_and_all_revisions(
    tmp_path, source_and_slice
):
    program, doc = source_and_slice
    raw = json.dumps(
        doc, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()
    assert encode_slice(doc) == raw
    name = legacy_revision(raw)
    path = tmp_path / "controls.db"
    with ControlStore(path, program) as store:
        assert save_slice(store, doc) == name
        assert save_slice(store, json.loads(raw), version=1) == name

    with ControlStore(path) as reopened:
        assert load_slice(reopened, name) == doc
        updated = {**doc, "room": 8}
        newer = save_slice(reopened, updated)
        assert newer != name
        assert load_slice(reopened, name) == doc
        assert load_slice(reopened, newer, version=1) == updated
        assert [
            (r["version"], r["payload"])
            for r in reopened.db.execute(
                "SELECT version, payload FROM dotbox_agi_slices WHERE name=?", (name,)
            )
        ] == [(1, raw)]

    # Independently created stores for identical program bytes can import a slice.
    copy = tmp_path / "COPY.COM"
    copy.write_bytes(program.read_bytes())
    with ControlStore(tmp_path / "import.db", copy) as imported:
        assert save_slice(imported, json.loads(raw)) == name
        assert load_slice(imported, name) == doc


def test_missing_revision_does_not_create_storage_on_read(tmp_path, source_and_slice):
    program, doc = source_and_slice
    with ControlStore(tmp_path / "controls.db", program) as store:
        missing = legacy_revision(b"missing slice")
        with pytest.raises(ValueError):
            load_slice(store, missing)
        assert (
            store.db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='dotbox_agi_slices'"
            ).fetchone()
            is None
        )
        saved = save_slice(store, doc)
        with pytest.raises(ValueError):
            load_slice(store, missing)
        assert load_slice(store, saved) == doc


@pytest.mark.parametrize("version", [2, True, 1.0, "1"])
def test_invalid_version_rejected_on_both_operations(
    tmp_path, source_and_slice, version
):
    program, doc = source_and_slice
    with ControlStore(tmp_path / "controls.db", program) as store:
        name = save_slice(store, doc)
        with pytest.raises(ValueError):
            save_slice(store, doc, version=version)
        with pytest.raises(ValueError):
            load_slice(store, name, version=version)
        assert load_slice(store, name) == doc


def test_program_binding_checked_even_for_correctly_named_payload(
    tmp_path, source_and_slice
):
    program, doc = source_and_slice
    other = tmp_path / "OTHER.COM"
    other.write_bytes(program.read_bytes() + b"\0")
    with ControlStore(tmp_path / "other.db", other) as store:
        with pytest.raises(ValueError):
            save_slice(store, doc)
        local = {
            **doc,
            "binding": {
                **doc["binding"],
                "program_sha256": sha256(other.read_bytes()).hexdigest(),
            },
        }
        local_name = save_slice(store, local)
        raw = encode_slice(doc)
        foreign_name = legacy_revision(raw)
        store.db.execute(
            "INSERT INTO dotbox_agi_slices(version, name, payload) VALUES (1, ?, ?)",
            (foreign_name, raw),
        )
        with pytest.raises(ValueError):
            load_slice(store, foreign_name)
        assert load_slice(store, local_name) == local


def test_open_store_rechecks_program_version_binding_after_tampering(
    tmp_path, source_and_slice
):
    program, doc = source_and_slice
    with ControlStore(tmp_path / "controls.db", program) as store:
        name = save_slice(store, doc)
        store.db.execute("UPDATE versions SET sha256=? WHERE id=1", ("0" * 64,))
        with pytest.raises(ValueError):
            load_slice(store, name)
        with pytest.raises(ValueError):
            save_slice(store, doc)


def test_noncanonical_bytes_and_valid_replacement_under_wrong_hash_are_rejected(
    tmp_path, source_and_slice
):
    program, doc = source_and_slice
    with ControlStore(tmp_path / "controls.db", program) as store:
        name = save_slice(store, doc)
        padded = encode_slice(doc) + b"\n"
        padded_name = legacy_revision(padded)
        store.db.execute(
            "INSERT INTO dotbox_agi_slices(version, name, payload) VALUES (1, ?, ?)",
            (padded_name, padded),
        )
        with pytest.raises(ValueError):
            load_slice(store, padded_name)

        other = encode_slice({**doc, "room": 8})
        store.db.execute(
            "UPDATE dotbox_agi_slices SET payload=? WHERE name=?", (other, name)
        )
        with pytest.raises(ValueError):
            load_slice(store, name)
        with pytest.raises(ValueError):
            save_slice(store, doc)
        assert (
            store.db.execute(
                "SELECT payload FROM dotbox_agi_slices WHERE name=?", (name,)
            ).fetchone()[0]
            == other
        )


def test_first_saves_across_separate_connections_keep_every_revision(
    tmp_path, source_and_slice
):
    program, doc = source_and_slice
    path = tmp_path / "controls.db"
    with ControlStore(path, program):
        pass
    changed = {**doc, "room": 8}
    barrier = Barrier(3, timeout=15)

    def save_independently(item):
        with ControlStore(path) as connection:
            barrier.wait()
            return save_slice(connection, item)

    with ThreadPoolExecutor(max_workers=3) as workers:
        first, duplicate, other = workers.map(save_independently, (doc, doc, changed))
    assert first == duplicate
    assert first != other
    with ControlStore(path) as reopened:
        assert (
            reopened.db.execute("SELECT COUNT(*) FROM dotbox_agi_slices").fetchone()[0]
            == 2
        )
        assert load_slice(reopened, first) == doc
        assert load_slice(reopened, other) == changed
