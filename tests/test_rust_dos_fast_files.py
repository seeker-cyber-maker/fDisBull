"""Check file identity and the guest's next read at both worker boundaries."""

import os
from pathlib import Path
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from fdisbull import rust_dos_acceleration as fast
from fdisbull import rust_dos_handles as handles
from fdisbull.rust_dos_probe import RustDOSProbeError
from test_rust_dos_fast_run import _debug, _project


native = pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires stock Rust-DOS")
# Open BYTE.DAT, read one byte at 0130, NOP, read another at 0131,
# store the DOS count or error code at 0132 and leave the handle open.
READ = bytes.fromhex(
    "ba4001 b8003d cd21 89c3 ba3001 b90100 b43f cd21 90 "
    "ba3101 b90100 b43f cd21 a33201 ebfe"
).ljust(64, b"\0") + b"BYTE.DAT\0"


@native
@pytest.mark.parametrize("case", ["stable", "renamed", "replaced", "identical_copy", "truncate"])
def test_advance_preserves_open_file_and_position(tmp_path, case):
    with _project(tmp_path, READ) as project:
        project.analyze()
        path = tmp_path / "guest" / "BYTE.DAT"
        path.write_bytes(b"XY")
        with _debug(project, tmp_path) as d:
            point = d.breakpoint("1000:0114")
            assert d.run(guest_ms=25)["outcome"] == "breakpoint"
            d.delete_breakpoint(point)
            d.step(1)  # clear the prior timed target by stepping over NOP
            assert d.memory("1000:0130", length=4)["hex"] == "58000000"
            if case == "truncate":
                path.write_bytes(b"X")
            elif case != "stable":
                path.rename(path.with_name("MOVED.DAT"))
                if case != "renamed":
                    path.write_bytes(b"XY" if case == "identical_copy" else b"XQ")
            result = d.run(guest_ms=500, fast_forward=True, timeout_ms=15000)
            assert result["outcome"] == "guest_time"
            if case in ("stable", "truncate"):
                assert result["acceleration"]["method"] == "profile_worker"
            else:
                assert result["acceleration"] == dict(method="ordinary", reason="file_handle_mismatch")
            assert d.memory("1000:0130", length=4)["hex"] == (
                "58000000" if case == "truncate" else "58590100")
            assert result["guest_stop_ns"] // 1_000_000 == result["until_ms"]


@native
@pytest.mark.parametrize("phase", ["before", "after"])
def test_no_replay_if_custody_unknown(tmp_path, phase, monkeypatch):
    with _project(tmp_path) as project, _debug(project, tmp_path) as d:
        original = fast.file_handles
        workers = []
        calls = []

        def inspect(probe, deadline):
            if probe is not d.probe:
                workers.append(probe)
                if phase == "before" or len(workers) == 2:
                    return None
            return original(probe, deadline)

        request = d.probe._json_request

        def record(method, path, *args, **kwargs):
            if path == "/api/control/resume":
                calls.append(path)
            return request(method, path, *args, **kwargs)

        monkeypatch.setattr(fast, "file_handles", inspect)
        monkeypatch.setattr(d.probe, "_json_request", record)
        if phase == "before":
            result = d.run(guest_ms=500, fast_forward=True, timeout_ms=15000)
            assert result["acceleration"] == dict(method="ordinary", reason="file_check_unavailable")
            assert len(calls) == 1 and not d.closed
        else:
            with pytest.raises(RustDOSProbeError, match="worker file handles"):
                d.run(guest_ms=500, fast_forward=True, timeout_ms=15000)
            assert not calls and d.closed
        assert workers and all(w.returncode is not None for w in workers)


def test_mac_records_require_pid_offsets_and_keep_duplicate_handles(monkeypatch):
    record = b"\0ar\0tREG\0D0x10\0o0t14\0i42\0n/data\0\n"
    payload = b"p7\0\nf3" + record + b"f4" + record
    monkeypatch.setattr(handles, "_lsof", lambda *args: payload)
    assert list(handles._mac_files(7, 0)) == [(Path("/data"), 16, 42, 14, "r")] * 2
    with pytest.raises(ValueError):
        list(handles._mac_files(8, 0))
    payload = payload.replace(b"o0t14\0", b"")
    with pytest.raises(KeyError):
        list(handles._mac_files(7, 0))


@pytest.mark.parametrize("name", ["functions.data", "functions.list", "functions0.data", "functions12.list"])
def test_mac_renderer_cache_recognizes_the_primary_and_numbered_slots(tmp_path, monkeypatch, name):
    cache = tmp_path.resolve()
    monkeypatch.setattr(handles, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(handles, "os", SimpleNamespace(getuid=lambda: 42, confstr=lambda _: str(cache)))
    path = cache / "com.apple.metal" / "12_345" / name
    assert handles._metal_cache(path, SimpleNamespace(st_uid=42, st_nlink=1))


def test_mac_renderer_cache_keeps_unrelated_files_and_other_owners(tmp_path, monkeypatch):
    cache = tmp_path.resolve()
    monkeypatch.setattr(handles, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(handles, "os", SimpleNamespace(getuid=lambda: 42, confstr=lambda _: str(cache)))
    folder = cache / "com.apple.metal" / "12_345"
    owner = SimpleNamespace(st_uid=42, st_nlink=1)
    for name in ("functions.data.tmp", "functions3.DAT", "functionsx.list", "functions-1.data", "other.list"):
        assert not handles._metal_cache(folder / name, owner)
    for wrong in (cache / "12_345", folder.parent / "12_345_6", folder / "3_4"):
        assert not handles._metal_cache(wrong / "functions.data", owner)
    for info in (SimpleNamespace(st_uid=7, st_nlink=1), SimpleNamespace(st_uid=42, st_nlink=2)):
        assert not handles._metal_cache(folder / "functions.list", info)


def test_mac_renderer_cache_does_not_hide_a_mounted_guest_file(tmp_path, monkeypatch):
    cache = tmp_path.resolve()
    folder = cache / "com.apple.metal" / "12_345"
    folder.mkdir(parents=True)
    data = folder / "functions.data"
    data.write_bytes(b"test")
    log = cache / "session.log"
    log.touch()
    probe = Mock(spec=handles.RustDOSProbe)
    probe.executable = cache / "emulator"
    probe.base_url = "unused"
    probe.log_path = log
    probe.process = Mock(spec=handles.subprocess.Popen, pid=77, args=[str(probe.executable)])
    probe.process.poll.return_value = None

    def inventory(pid, deadline):
        assert pid == 77
        for path in (log, data):
            info = path.stat()
            yield path, info.st_dev, info.st_ino, 2, "u"

    monkeypatch.setattr(handles, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(handles, "os", SimpleNamespace(getuid=lambda: data.stat().st_uid, confstr=lambda _: str(cache)))
    monkeypatch.setattr(handles, "_mac_files", inventory)
    probe.game_dir = cache / "guest"
    assert handles.file_handles(probe, time.monotonic() + 10) == {}
    probe.game_dir = folder
    info = data.stat()
    assert handles.file_handles(probe, time.monotonic() + 10) == {
        (data, info.st_dev, info.st_ino, 2, "u", 4): 1
    }


def test_never_inspect_unowned_pid():
    assert handles.file_handles(object(), time.monotonic() + 1) is None


@native
@pytest.mark.parametrize("close", [True, False])
def test_worker_writes_and_optionally_closes_file(tmp_path, close):
    # DOS create, write Z, optionally close, then spin.
    code = bytes.fromhex("ba4001 b43c 31c9 cd21 89c3 ba3001 b90100 b440 cd21")
    if close:
        code += bytes.fromhex("b43e cd21")
    program = (code + b"\xeb\xfe").ljust(48, b"\0") + b"Z" + bytes(15) + b"BYTE.DAT\0"
    with _project(tmp_path, program) as project, _debug(project, tmp_path) as d:
        result = d.run(guest_ms=500, fast_forward=True, timeout_ms=15000)
        assert result["outcome"] == "guest_time"
        assert result["acceleration"]["method"] == "profile_worker"
        assert (tmp_path / "guest" / "BYTE.DAT").read_bytes() == b"Z"
        assert d.run(guest_ms=1)["outcome"] == "guest_time"


@native
def test_unavailable_inventory_never_starts_worker(tmp_path, monkeypatch):
    with _project(tmp_path) as project, _debug(project, tmp_path) as d:
        monkeypatch.setattr(handles, "sys", type("Platform", (), {"platform": "unsupported"}))

        def unexpected(*args, **kwargs):
            pytest.fail("launched a worker without descriptor support")

        monkeypatch.setattr(fast, "RustDOSProbe", unexpected)
        result = d.run(guest_ms=500, fast_forward=True, timeout_ms=15000)
        assert result["acceleration"] == dict(method="ordinary", reason="file_check_unavailable")
        assert result["outcome"] == "guest_time"


def test_still_open_writable_file_never_ignored(tmp_path, monkeypatch):
    from collections import Counter
    from types import SimpleNamespace

    source = SimpleNamespace(game_dir=tmp_path)
    target = object()
    entry = (tmp_path / "BYTE.DAT", 1, 2, 0, "u", 1)
    original = Counter([entry])
    waits = []
    monkeypatch.setattr(fast, "file_handles", lambda p, t: original if p is source else Counter())
    monkeypatch.setattr(fast.time, "sleep", waits.append)
    assert fast._handle_check(source, target, original, True, time.monotonic() + 10) == "file_handle_mismatch"
    assert len(waits) == 1


def test_linux_procfs_records_use_regular_descriptors_only(tmp_path, monkeypatch):
    # Synthetic procfs tree. Never inspect a real process by test PID.
    proc = tmp_path / "proc"
    child = proc / "77"
    (child / "fd").mkdir(parents=True)
    (child / "fdinfo").mkdir()
    regular = tmp_path / "byte.dat"
    regular.write_bytes(b"test")
    (child / "fd" / "3").symlink_to(regular)
    (child / "fd" / "4").symlink_to(tmp_path, target_is_directory=True)
    (child / "fdinfo" / "3").write_bytes(b"pos:\t2\nflags:\t0100002\n")
    monkeypatch.setattr(handles, "Path", lambda name: proc if name == "/proc" else Path(name))
    info = regular.stat()
    assert list(handles._linux_files(77, time.monotonic() + 5)) == [
        (regular, info.st_dev, info.st_ino, 2, "u")]


def test_load_warning_is_scoped_to_request():
    from types import SimpleNamespace

    lines = [
        dict(cause=4, line="[STATE] sample was open and can't be opened again"),
        dict(cause=4, line="[STATE] Loaded example"),
        dict(cause=5, line="[STATE] Loaded example"),
    ]
    probe = SimpleNamespace(_json_request=lambda *a, **kw: {"lines": lines})
    assert handles.restored_files(probe, 4) is False
    assert handles.restored_files(probe, 5) is True
    assert handles.restored_files(probe, 6) is None


@pytest.mark.parametrize("page", [
    None, [], {}, {"lines": None}, {"lines": [None]}, {"lines": [dict(cause=1, line=False)]},
    {"lines": [dict(cause=True, line="[STATE] Loaded example")]},
    {"lines": [dict(cause=1, line="[STATE] Other message")]}, RustDOSProbeError("log unavailable"),
])
def test_missing_or_malformed_log_cannot_confirm_load(page):
    from types import SimpleNamespace

    def request(*args, **kwargs):
        if isinstance(page, Exception):
            raise page
        return page

    assert handles.restored_files(SimpleNamespace(_json_request=request), 1) is None
