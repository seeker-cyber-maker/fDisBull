"""Compare ordinary guest descriptors with two authored Rust-DOS holder records."""
import json
import os
from types import SimpleNamespace
import time
from unittest.mock import Mock

import pytest

from fdisbull import rust_dos_acceleration as fast, rust_dos_handles as handles


@pytest.fixture
def pair(tmp_path, monkeypatch):
    home = (tmp_path / "profile").resolve()
    directory = home / "Library/Application Support/rust-dos/run-lock/holders"
    directory.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("RUST_DOS_RUN_LOCK_DIR", raising=False)
    monkeypatch.setattr(handles, "sys", SimpleNamespace(platform="darwin"))
    guest = tmp_path.resolve() / "guest"
    guest.mkdir()
    children = {}

    def child(pid):
        probe = Mock(spec=handles.RustDOSProbe)
        probe.executable = home / "rust-dos"
        probe.game_dir = guest
        probe.log_path = home / f"output-{pid}.log"
        probe.log_path.touch()
        probe.process = Mock(spec=handles.subprocess.Popen, pid=pid, args=[str(probe.executable)])
        probe.process.poll.return_value = None
        instance = f"{pid:016x}"
        address = f"127.0.0.1:{24000 + pid}"
        probe.base_url = "http://" + address
        probe.native_features = frozenset()
        probe.native_instance = None
        version = {"api_version": 1, "instance": instance, "name": "rust-dos"}
        status = {"instance": instance, "paused": True}
        probe.status.return_value = status

        def query(method, path, **kwargs):
            assert method == "GET" and 0 < kwargs["timeout"] <= 2.0
            return {"/api/version": version, "/api/status": status}[path]

        probe._json_request.side_effect = query
        lock = directory / f"{pid}.lock"
        lock.touch()
        record = directory / f"{pid}.json"
        info = dict(protocol=2, pid=pid, program="rust-dos", name=None, mode="shared",
                    state="holding", asked=1700000000, held=1700000001,
                    instance=instance, debug_server=address)
        record.write_text(json.dumps(info))
        session = SimpleNamespace(probe=probe, path=lock, record=record, info=info,
                                  version=version, status=status, extra=[], offset=0, access="u")
        children[pid] = session
        return session

    def inventory(pid, deadline):
        session = children[pid]
        files = [(session.probe.log_path, 0, "w"), *session.extra]
        if session.path is not None:
            files.append((session.path, session.offset, session.access))
        for path, position, mode in files:
            st = path.stat()
            yield path, st.st_dev, st.st_ino, position, mode

    monkeypatch.setattr(handles, "_mac_files", inventory)
    return child(71), child(72)


def observe(session):
    return handles.file_handles(session.probe, time.monotonic() + 5)


def compare(pair):
    a, b = pair
    return fast._handle_check(a.probe, b.probe, observe(a), True, time.monotonic() + 5)


def test_distinct_verified_holders_compare_equal_but_do_not_disappear(pair):
    a, b = pair
    before = [(x.path.stat().st_ino, x.record.read_bytes()) for x in pair]
    assert a.path != b.path
    assert observe(a) and observe(a) == observe(b)
    assert compare(pair) is None
    assert before == [(x.path.stat().st_ino, x.record.read_bytes()) for x in pair]
    b.path = None
    assert compare(pair) in {"file_handle_mismatch", "file_check_unavailable"}


@pytest.mark.parametrize(("field", "bad"), [
    ("protocol", 1), ("protocol", 2.0), ("pid", 71), ("pid", "72"),
    ("program", "rust-dos-lock"), ("name", "another client"),
    ("mode", "exclusive"), ("state", "waiting"), ("instance", "7" * 16),
    ("debug_server", "127.0.0.1:1"),
])
def test_holder_must_belong_to_the_same_running_child(pair, field, bad):
    _, b = pair
    b.record.write_text(json.dumps({**b.info, field: bad}))
    assert compare(pair) in {"file_handle_mismatch", "file_check_unavailable"}


@pytest.mark.parametrize("case", [
    "guest", "moved", "other-directory", "nonempty", "missing", "record-directory",
    "lock-symlink", "record-symlink", "link-lock", "link-record", "offset", "readonly",
    "malformed", "duplicate-key", "oversized", "redirect", "replacement", "endpoint-gone",
    "foreign-owner", "duplicate-handle",
])
def test_unproven_or_guest_handles_stay_distinct(pair, case, monkeypatch):
    a, b = pair
    if case == "guest":
        for child in pair:
            child.probe.game_dir = child.path.parent
    elif case in {"moved", "other-directory"}:
        for child in pair:
            root = child.probe.game_dir if case == "moved" else child.path.parents[3] / "unrelated"
            other = root / "run-lock/holders"
            other.mkdir(parents=True, exist_ok=True)
            child.path = child.path.rename(other / child.path.name)
            child.record = child.record.rename(other / child.record.name)
    elif case == "nonempty":
        b.path.write_bytes(b"x")
    elif case == "missing":
        b.record.rename(b.record.with_suffix(".saved"))
    elif case == "record-directory":
        b.record.rename(b.record.with_suffix(".saved"))
        b.record.mkdir()
    elif case in {"lock-symlink", "record-symlink", "link-lock", "link-record"}:
        path = b.record if "record" in case else b.path
        alias = path.with_suffix(".other")
        if "symlink" in case:
            path.rename(alias)
            path.symlink_to(alias)
        else:
            os.link(path, alias)
    elif case == "offset":
        b.offset = 1
    elif case == "readonly":
        b.access = "r"
    elif case == "malformed":
        b.record.write_text("[]")
    elif case == "duplicate-key":
        b.record.write_text('{"pid":71,' + json.dumps(b.info)[1:])
    elif case == "oversized":
        b.record.write_text(json.dumps(b.info) + " " * 65536)
    elif case == "redirect":
        monkeypatch.setenv("RUST_DOS_RUN_LOCK_DIR", str(a.path.parent.parent / "custom"))
    elif case == "replacement":
        b.version["instance"] = b.status["instance"] = "c" * 16
    elif case == "endpoint-gone":
        b.probe.status.side_effect = b.probe._json_request.side_effect = TimeoutError()
    elif case == "foreign-owner":
        uid = os.getuid()
        monkeypatch.setattr(handles.os, "getuid", lambda: uid + 1)
    else:
        assert case == "duplicate-handle"
        b.extra.append((b.path, 0, "u"))
    assert compare(pair) in {"file_handle_mismatch", "file_check_unavailable"}


def test_valid_bookkeeping_never_masks_a_user_file_difference(pair):
    a, b = pair
    data = a.probe.game_dir / "72.lock"
    data.touch()
    a.extra.append((data, 0, "r"))
    b.extra.append((data, 1, "r"))
    assert compare(pair) == "file_handle_mismatch"
    b.extra[0] = (data, 0, "r")
    assert compare(pair) is None

def test_an_unrecognized_extra_descriptor_is_still_visible(pair):
    a, b = pair
    unrelated = a.path.parent / "999.lock"
    unrelated.touch()
    b.extra.append((unrelated, 0, "u"))
    assert compare(pair) == "file_handle_mismatch"


def test_unmatched_emulator_record_in_the_guest_never_becomes_bookkeeping(pair):
    a, b = pair
    for child in pair:
        child.probe.game_dir = child.path.parents[1]
    left = observe(a)
    right = observe(b)
    assert left and right and left != right
    assert any(k[0] == a.path for k in left)
    assert any(k[0] == b.path for k in right)


def test_missing_holders_on_both_sides_preserves_the_legacy_case(pair):
    for child in pair:
        child.path = None
    assert observe(pair[0]) == observe(pair[1]) == {}
    assert compare(pair) is None


def test_lookalike_symlink_to_a_holder_is_not_accepted_as_the_descriptor_path(pair):
    _, b = pair
    alias = b.path.parents[2] / "alias.lock"
    alias.symlink_to(b.path)
    b.path = alias
    assert compare(pair) in {"file_handle_mismatch", "file_check_unavailable"}


def test_parent_directory_alias_is_not_an_ordinary_default_profile(pair):
    a, b = pair
    directory = a.path.parent
    changed = directory.rename(directory.with_name("different"))
    directory.symlink_to(changed, target_is_directory=True)
    assert compare(pair) in {"file_handle_mismatch", "file_check_unavailable"}


def test_dead_child_cannot_vouch_for_a_holder(pair):
    _, b = pair
    b.probe.process.poll.return_value = 0
    assert observe(b) is None
    assert compare(pair) == "file_check_unavailable"

@pytest.mark.parametrize("field", ["instance", "debug_server", "state", "asked", "held", "pid"])
def test_missing_owner_fields_never_establish_a_comparison(pair, field):
    _, b = pair
    del b.info[field]
    b.record.write_text(json.dumps(b.info))
    assert compare(pair) in {"file_handle_mismatch", "file_check_unavailable"}


@pytest.mark.parametrize("failure", ["status", "instance", "name", "api", "live-file", "holder"])
def test_check_the_live_child_and_the_original_file(pair, failure):
    _, b = pair
    if failure == "status":
        b.status["paused"] = False
    elif failure == "instance":
        b.status["instance"] = "b" * 16
    elif failure == "name":
        b.version["name"] = "other"
    elif failure == "api":
        b.version["api_version"] = True
    elif failure == "live-file":
        def replace(**kwargs):
            b.path.rename(b.path.with_suffix(".old"))
            b.path.touch()
            return b.status
        b.probe.status.side_effect = replace
    else:
        b.info["held"] = b.info["asked"] - 1
        b.record.write_text(json.dumps(b.info))
    assert compare(pair) in {"file_handle_mismatch", "file_check_unavailable"}

@pytest.mark.parametrize("case", ["companion", "new-link", "new-bytes", "lock-retimed", "parent-exit"])
def test_holder_checks_are_still_current_at_the_end_of_the_query(pair, case):
    _, b = pair

    def change(**kwargs):
        if case == "companion":
            b.record.write_text(json.dumps({**b.info, "state": "waiting"}))
        elif case == "new-link":
            if b.path.stat().st_nlink == 1:
                os.link(b.path, b.path.with_suffix(".another"))
        elif case == "new-bytes":
            b.path.write_bytes(b"changed")
        elif case == "lock-retimed":
            stamp = b.path.stat()
            os.utime(b.path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 2_000_000_000))
        else:
            b.probe.process.poll.return_value = 1
        return b.status

    b.probe.status.side_effect = change
    assert compare(pair) in {"file_handle_mismatch", "file_check_unavailable"}

@pytest.mark.parametrize("case", ["float", "boolean", "replaced", "reordered", "retimed"])
def test_holder_record_must_be_the_same_file_and_bytes_during_verification(pair, case):
    _, b = pair
    if case == "boolean":
        b.info["asked"] = 1
        b.record.write_text(json.dumps(b.info))

    def change(**kwargs):
        if case == "float":
            b.record.write_text(json.dumps({**b.info, "protocol": 2.0}))
        elif case == "boolean":
            b.record.write_text(json.dumps({**b.info, "asked": True}))
        elif case == "reordered":
            b.record.write_text(json.dumps(b.info, sort_keys=True))
        elif case == "retimed":
            st = b.record.stat()
            os.utime(b.record, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))
        else:
            original = b.record.rename(b.record.with_suffix(".saved"))
            b.record.write_bytes(original.read_bytes())
            assert not original.samefile(b.record)
        # A comparison of parsed dictionaries alone misses every case here.
        assert json.loads(b.record.read_bytes()) == b.info
        return b.status

    b.probe.status.side_effect = change
    assert compare(pair) in {"file_handle_mismatch", "file_check_unavailable"}
