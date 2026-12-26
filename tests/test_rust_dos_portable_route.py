"""Replay one persisted counter route on both live DOS emulators."""
import os

import pytest

from fdisbull.project import Project
from native_fixture import WAIT_FOR_DOS_VIDEO


pytestmark = pytest.mark.skipif(
    not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
    reason="requires RUST_DOS_BIN and FDISBULL_DOSBOX",
)


def _stop_at(address):
    return [
        {"op": "breakpoint", "address": address, "as": "point"},
        {"op": "run", "timeout_ms": 5000, "expect": "breakpoint"},
        {"op": "delete-breakpoint", "breakpoint_id": "$point.breakpoint_id"},
    ]


def _counter_route(tmp_path, advance):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "COUNT.COM"
    # Jump to 010E, wait for video, load AX=9 and return to the store at
    # 0103. The two stores, increment, loop and counter keep their addresses.
    binary.write_bytes(bytes.fromhex("eb0c 90 a30c01 40 a30c01 ebfe 0000")
                       + WAIT_FOR_DOS_VIDEO + bytes.fromhex("b80900 ebdf"))
    database = tmp_path / "counter.fdb"
    observe = [
        {"op": "registers", "as": "regs"},
        {"op": "memory", "address": "1000:010C", "length": 2, "as": "counter"},
    ]
    before = [
        *observe,
        {"op": "assert", "value": "$regs.project_address", "equals": "0x10106"},
        {"op": "assert", "value": "$regs.general.eax", "equals": "0x00000009"},
        {"op": "assert", "value": "$counter.hex", "equals": "0900"},
    ]
    after = [
        *advance, *observe,
        {"op": "assert", "value": "$regs.general.eax", "equals": "0x0000000A"},
    ]
    steps = [
        *_stop_at("1000:0106"), *before,
        {"op": "save-anchor-stone", "as": "stone"},
        *after,
        {"op": "load-anchor-stone", "artifact": "$stone.artifact"},
        *before, *after,
    ]
    with Project.create(database, binary, image="com") as project:
        project.analyze()
        saved = project.debug_save_script("counter.json", {"format": "fdisbull-script-1", "steps": steps})
    return database, saved, steps


def _replay(database, saved, steps, *, real_mode=False):
    results = {}
    for backend, exe, options in [("dosbox", "FDISBULL_DOSBOX", {}),
                                  ("rust-dos", "RUST_DOS_BIN", {"deterministic": True, "real_mode": real_mode})]:
        with Project(database) as project:
            with project.debugger(os.environ[exe], database.parent / "game", backend=backend, **options) as session:
                report = session.script(script_id=saved["script_id"])
                assert report["ok"], (backend, report["error"])
                assert report["completed_steps"] == len(steps)
                assert report["script_sha256"] == saved["sha256"]
                results[backend] = report["steps"]
    return results


def _observations(records):
    pcs = [s["result"]["project_address"] for s in records if s["op"] == "registers"]
    words = [s["result"]["hex"] for s in records if s["op"] == "memory"]
    return list(zip(pcs, words, strict=True))


def test_same_saved_counter_route(tmp_path):
    # Stop at each next PC to isolate the increment from its store.
    advance = _stop_at("1000:0107") + [
        {"op": "registers", "as": "inc"},
        {"op": "assert", "value": "$inc.project_address", "equals": "0x10107"},
        {"op": "assert", "value": "$inc.general.eax", "equals": "0x0000000A"},
        {"op": "memory", "address": "1000:010C", "length": 2, "as": "pending"},
        {"op": "assert", "value": "$pending.hex", "equals": "0900"},
    ] + _stop_at("1000:010A")
    for records in _replay(*_counter_route(tmp_path, advance)).values():
        assert _observations(records) == [
            ("0x10106", "0900"), ("0x10107", "0900"), ("0x1010a", "0a00"),
        ] * 2


@pytest.mark.parametrize("real_mode", [False, True])
def test_trace_immediately_after_delete_without_a_checkpoint(tmp_path, real_mode):
    # A save between deletion and trace would replace DOSBox-X's last_stop.
    # Verify the original stopped instruction and both subsequent boundaries.
    database, _, _ = _counter_route(tmp_path, [])
    steps = _stop_at("1000:0106") + [
        {"op": "trace-until", "until": {"kind": "mnemonic", "equals": "inc"},
         "max_steps": 0, "as": "here"},
        {"op": "assert", "value": "$here.matched", "equals": True},
        {"op": "trace-until", "until": {"kind": "mnemonic", "equals": "jmp"},
         "max_steps": 2, "as": "there"},
        {"op": "assert", "value": "$there.exact_stop", "equals": True},
        {"op": "registers", "as": "after"},
        {"op": "memory", "address": "1000:010C", "length": 2, "as": "counter"},
    ]
    with Project(database) as project:
        saved = project.debug_save_script("deleted.json", {"format": "fdisbull-script-1", "steps": steps})
    for backend, records in _replay(database, saved, steps, real_mode=real_mode).items():
        assert _observations(records) == [("0x1010a", "0a00")]
        first, second = (s["result"] for s in records if s["op"] == "trace-until")
        assert first["steps"] == 0 and second["steps"] == 2
        if backend == "dosbox":
            point = records[0]["result"]["breakpoint_id"]
            assert first["released_breakpoint_id"] == second["released_breakpoint_id"] == point


def test_native_trace_count_has_different_stop_positions(tmp_path):
    reports = _replay(*_counter_route(tmp_path, [{"op": "trace", "count": 2}]))
    for records in reports.values():
        assert [s["result"]["metadata"]["event_count"] for s in records if s["op"] == "trace"] == [2, 2]
    # DOSBox stops before the last observed instruction. Rust-DOS executes it.
    assert _observations(reports["dosbox"]) == [("0x10106", "0900"), ("0x10107", "0900")] * 2
    assert _observations(reports["rust-dos"]) == [("0x10106", "0900"), ("0x1010a", "0a00")] * 2


@pytest.mark.parametrize("resident", [False, True])
def test_return_byte_and_process_kind_in_a_saved_route(tmp_path, resident):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "EXIT.COM"
    binary.write_bytes(bytes.fromhex("ba2000 b82531 cd21" if resident else "b8254c cd21"))
    kind = "guest_tsr" if resident else "guest_exit"
    steps = [
        {"op": "run", "expect": kind, "as": "end", "timeout_ms": 5000},
        {"op": "assert", "value": "$end.stop.exit_code", "equals": 37},
        {"op": "assert", "value": "$end.stop.guest_exit.resident", "equals": resident},
        {"op": "assert", "value": "$end.stop.context", "equals": "dos-process"},
    ]
    database = tmp_path / "exit.fdb"
    with Project.create(database, binary, image="com") as project:
        saved = project.debug_save_script("exit.json", {"format": "fdisbull-script-1", "steps": steps})
    reports = _replay(database, saved, steps)
    assert list(game.iterdir()) == [binary]
    for backend, results in reports.items():
        stop = results[0]["result"]["stop"]
        field = "code" if backend == "rust-dos" else "requested_exit_code"
        assert stop["exit_code_source"] == field and stop["guest_exit"][field] == 37
        assert stop["resume_pc"] is None


@pytest.mark.parametrize("real_mode", [False, True])
def test_saved_trace_until_after_removing_the_execution_point(tmp_path, real_mode):
    advance = [{"op": "trace-until", "until": {"kind": "mnemonic", "equals": "jmp"}, "max_steps": 2}]
    reports = _replay(*_counter_route(tmp_path, advance), real_mode=real_mode)
    for records in reports.values():
        assert _observations(records) == [("0x10106", "0900"), ("0x1010a", "0a00")] * 2
        stops = [s["result"] for s in records if s["op"] == "trace-until"]
        assert all(s["matched"] and s["exact_stop"] and s["steps"] == 2 for s in stops)


@pytest.mark.parametrize("real_mode", [False, True])
def test_saved_before_last_view_stops_at_the_same_pending_instruction(tmp_path, real_mode):
    advance = [
        {"op": "trace", "count": 1, "view": "before-last", "as": "single"},
        {"op": "assert", "value": "$single.metadata.trace_window.pending_project_address", "equals": "0x10106"},
        {"op": "registers", "as": "same"},
        {"op": "assert", "value": "$same.general.eax", "equals": "0x00000009"},
        {"op": "trace", "count": 2, "view": "before-last", "as": "pair"},
        {"op": "assert", "value": "$pair.metadata.trace_window.pending_project_address", "equals": "0x10107"},
        {"op": "assert", "value": "$pair.metadata.trace_window.complete", "equals": True},
    ]
    reports = _replay(*_counter_route(tmp_path, advance), real_mode=real_mode)
    for backend, records in reports.items():
        pcs = [s["result"]["project_address"] for s in records if s["op"] == "registers"]
        assert pcs == ["0x10106", "0x10106", "0x10107"] * 2
        assert [s["result"]["hex"] for s in records if s["op"] == "memory"] == ["0900"] * 4
        traces = [s["result"]["metadata"] for s in records if s["op"] == "trace"]
        assert [t["event_count"] for t in traces] == ([1, 2] if backend == "dosbox" else [0, 1]) * 2
        windows = [t["trace_window"] for t in traces]
        assert [w["observed_count"] for w in windows] == [1, 2] * 2
        assert all(w["complete"] and w["pending_instruction_completed"] is False for w in windows)
