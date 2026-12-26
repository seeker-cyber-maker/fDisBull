"""Public deterministic runs with a checked disposable profile worker."""

import os

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_transfer import snapshot


pytestmark = pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
# 0100 INC AX, 0101 INC BX, 0102 INC word [0200], 0106 JMP 0100.
LOOP = bytes.fromhex("40 43 ff060002 ebf8").ljust(258, b"\0")


def _project(tmp_path, program=LOOP):
    guest = tmp_path / "guest"
    guest.mkdir()
    path = guest / "TEST.COM"
    path.write_bytes(program)
    return Project.create(tmp_path / "debug.fdb", path, image="com")


def _debug(project, tmp_path, real_mode=False):
    return project.debugger(os.environ["RUST_DOS_BIN"], tmp_path / "guest", backend="rust-dos",
                            deterministic=True, real_mode=real_mode)


def _run_fast(session, reason):
    original = session.probe.process
    result = session.run(guest_ms=3000, fast_forward=True, timeout_ms=20000)
    assert session.probe.process.pid == original.pid and original.poll() is None
    assert result["fast_forward_requested"] is True
    assert result["status"]["paused"] is True and result["status"]["stop"]["reason"] == "load"
    live = session.probe.status()
    assert (live["state_seq"], live["stop_seq"]) == (result["status"]["state_seq"], result["status"]["stop_seq"])
    evidence = result["acceleration"]
    assert evidence["method"] == "profile_worker" and evidence["worker_reaped"] is True
    assert evidence["worker_stop"]["reason"] == reason
    assert result["stop"]["source"] == "profile_worker"
    assert result["stop"]["native_kind"] == result["stop"]["reason"] == reason
    assert result["native_stop"] == evidence["worker_stop"]
    # An early stop may happen before activation, even with a worker.
    expected = reason == "time"
    assert result["fast_forward_effective"] is expected
    assert evidence["batching"]["observed"] is expected
    if expected:
        assert evidence["batching"]["complete"] and evidence["batching"]["consecutive"] >= 2
    return result


@pytest.mark.parametrize("real_mode", [False, True])
def test_public_run_preserves_parent_and_matches_ordinary_continuation(tmp_path, real_mode):
    with _project(tmp_path) as project:
        trials = []
        for fast in (False, True):
            with _debug(project, tmp_path, real_mode) as session:
                original = session.probe.process
                start = snapshot(session.probe)
                assert start["cpu_mode"] == ("real" if real_mode else "v86")
                result = (_run_fast(session, "time") if fast
                          else session.run(guest_ms=3000, timeout_ms=20000))
                assert result["outcome"] == "guest_time" and not result["timed_out"]
                after = snapshot(session.probe)
                assert result["guest_start_ns"] == start["guest_ns"]
                assert result["guest_stop_ns"] == after["guest_ns"]
                assert after["guest_ns"] // 1_000_000 == start["guest_ns"] // 1_000_000 + 3000
                ordinary = session.run(guest_ms=100, timeout_ms=10000)
                assert ordinary["outcome"] == "guest_time"
                assert ordinary["status"]["stop"]["reason"] == "time"
                assert not ordinary["fast_forward_requested"] and not ordinary["fast_forward_effective"]
                continued = snapshot(session.probe)
                assert continued["guest_ns"] // 1_000_000 == after["guest_ns"] // 1_000_000 + 100
                assert start["cycles_per_ms"] == after["cycles_per_ms"] == continued["cycles_per_ms"] == 10000
                assert start["icount"] < after["icount"] < continued["icount"]
                assert len({cut["ram_sha256"] for cut in (start, after, continued)}) == 3
                assert session.probe.process.pid == original.pid and original.poll() is None
                trials.append((start, after, continued))
            assert original.returncode == 0
        assert trials[0] == trials[1]


def test_public_run_keeps_exit_code_separate_from_parent_load(tmp_path):
    with _project(tmp_path, bytes.fromhex("b8 25 4c cd 21")) as project:
        with _debug(project, tmp_path) as session:
            result = _run_fast(session, "program_exit")
            assert result["outcome"] == "guest_exit" and not result["timed_out"]
            assert result["acceleration"]["worker_stop"]["exit"] == {
                "name": "TEST.COM", "code": 37, "resident": False, "aborted": False}
            assert result["status"]["program"] == ""
            with pytest.raises(ValueError, match="ended"):
                session.run(guest_ms=1)


def test_public_run_rearms_execution_point_and_allows_deletion(tmp_path):
    with _project(tmp_path) as project:
        project.analyze()
        with _debug(project, tmp_path) as session:
            point = session.breakpoint("1000:0102")
            result = _run_fast(session, "breakpoint")
            assert result["outcome"] == "breakpoint"
            assert result["stop"]["instruction_completed"] is False
            assert result["stop"]["causing_instruction"] == result["stop"]["resume_pc"]
            assert int(result["stop"]["resume_pc"]["offset"], 16) == 0x102
            assert result["breakpoint_id"] == point["breakpoint_id"]
            stopped = snapshot(session.probe)
            assert stopped["registers"]["eip"] == 0x102
            assert stopped["registers"]["eax"] == stopped["registers"]["ebx"] == 1
            assert session.memory("1000:0200", length=2)["hex"] == "0000"
            assert session.probe.breakpoints()["breakpoints"]
            assert session.delete_breakpoint(point)["deleted"] == point["breakpoint_id"]
            assert not session.probe.breakpoints()["breakpoints"]
            assert session.run(guest_ms=100)["outcome"] == "guest_time"
            assert snapshot(session.probe)["icount"] > stopped["icount"]
            assert session.memory("1000:0200", length=2)["hex"] != "0000"


def test_long_idle_interval_exceeds_native_frame_history_and_resumes_once(tmp_path, monkeypatch):
    # Wake on interrupts, count wakeups, and wait again. This covers over
    # 1,024 fast batches without needing a large CPU-bound guest workload.
    from fdisbull.rust_dos_probe import RustDOSProbe

    with _project(tmp_path, bytes.fromhex("fb f4 40 ebfc")) as p, _debug(p, tmp_path) as d:
        original = RustDOSProbe._json_request
        resumes = []

        def observe(probe, method, path, *args, **kwargs):
            if method == "POST" and path == "/api/control/resume":
                resumes.append(probe.process.pid)
            return original(probe, method, path, *args, **kwargs)

        monkeypatch.setattr(RustDOSProbe, "_json_request", observe)
        start = snapshot(d.probe)
        result = d.run(guest_ms=150000, fast_forward=True, timeout_ms=30000)
        assert result["outcome"] == "guest_time" and result["fast_forward_effective"]
        proof = result["acceleration"]
        assert proof["batching"]["complete"] and proof["batching"]["records"] > 1024
        assert proof["frame_pages"] > 1 and proof["worker_reaped"]
        assert len(resumes) == 1 and resumes[0] != d.probe.process.pid
        end = snapshot(d.probe)
        assert end["icount"] > start["icount"]
        assert end["guest_ns"] // 1_000_000 == start["guest_ns"] // 1_000_000 + 150000
        assert d.run(guest_ms=50)["outcome"] == "guest_time"
        assert len(resumes) == 2 and resumes[-1] == d.probe.process.pid
