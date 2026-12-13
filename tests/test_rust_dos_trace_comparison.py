"""An experiment can differ in one register and converge before the final pause."""
import json
import os

import pytest

from fdisbull.project import Project
from native_fixture import WAIT_FOR_DOS_VIDEO


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="needs paired DOS emulators")
@pytest.mark.parametrize("real_mode", [False, True])
@pytest.mark.parametrize("count", [2, 3])
def test_transient_register_change_survives_a_shared_trace_window(tmp_path, real_mode, count):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "TEMP.COM"
    # AX = [0120h], then clear AX. Both executions end at the same self-loop.
    main = WAIT_FOR_DOS_VIDEO + bytes.fromhex("a12001 31c0 90 ebfe")
    binary.write_bytes(main.ljust(32, b"\0") + b"\x11\x11")
    script = {"format": "fdisbull-script-1", "steps": [
        {"op": "trace", "count": count, "view": "before-last"},
        {"op": "run", "expect": "breakpoint", "timeout_ms": 5000},
    ]}
    with Project.create(tmp_path / "temp.fdb", binary, image="com") as project:
        project.analyze()
        layer = project.debug_layer("alternate source word", kind="ram", patches=[
            {"address": "1000:0120", "expected_hex": "1111", "data_hex": "2222"}])["layer"]
        for backend, executable in (("dosbox", "FDISBULL_DOSBOX"), ("rust-dos", "RUST_DOS_BIN")):
            options = dict(deterministic=True, real_mode=real_mode) if backend == "rust-dos" else {}
            with project.debugger(os.environ[executable], game, backend=backend, **options) as d:
                entry = d.breakpoint("1000:0111")
                assert d.run(timeout_ms=8000)["outcome"] == "breakpoint"
                d.delete_breakpoint(entry["breakpoint_id"])
                assert d.registers()["project_address"] == "0x10111"
                d.breakpoint("1000:0117")
                saved = d.save_experiment("temporary AX", script=script)["artifact"]
                for active in ([], [layer]):
                    outcome = d.compare_experiment(saved, layers=active, timeout_ms=30000)
                    assert outcome["ok"] and outcome["baseline_restored"], outcome["error"]
                    comparison = outcome["comparison"]
                    assert not comparison["registers"] and not comparison["memory"], comparison
                    trace = comparison["traces"][0]
                    diff = trace["first_observed_difference"]
                    ids = [trace[which + "_artifact"] for which in ("baseline", "layer")]
                    docs = [json.loads(project.db.execute("SELECT data FROM debug_artifacts WHERE id=?", (i,))
                                       .fetchone()["data"]) for i in ids]
                    if active and backend == "rust-dos":
                        values = [doc["pending"]["registers"]["eax"] if count == 2
                                  else int(doc["events"][1]["eax"], 16) for doc in docs]
                        assert values == [0x1111, 0x2222]
                    assert comparison["observed_difference"] is bool(active), (backend, comparison)
                    if active:
                        assert diff and diff["index"] == 1, (backend, trace)
                        if backend == "rust-dos":
                            assert trace["semantics"] == "rust-dos-native-prefix-and-paused-boundary"
                            assert diff["fields"] == ["registers"]
                            assert trace["baseline_count"] == trace["layer_count"] == count
                            if count == 2:
                                assert diff["baseline"]["native_fetch"] is False
                                assert diff["layer"]["observation"]["instruction_completed"] is False
                                assert all(doc["native_trace"]["count"] == len(doc["events"]) == 1 for doc in docs)
                    else:
                        assert diff is None
                    assert d.memory("1000:0120", length=2)["hex"] == "1111"
