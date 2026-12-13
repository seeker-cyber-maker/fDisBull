"""Bounded native Rust-DOS rewind with immutable branching evidence."""

import json
import os

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_probe import RustDOSStateConflict
from fdisbull.rust_dos_rewind import RustDOSRewindMixin


@pytest.fixture
def live(tmp_path, request):
    if not os.environ.get("RUST_DOS_BIN"):
        pytest.skip("requires RUST_DOS_BIN")
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "LOOP.COM"
    binary.write_bytes(bytes.fromhex("40 43 41 ebfb"))
    with Project.create(tmp_path / "test.fdb", binary, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos",
                              deterministic=getattr(request, "param", False)) as debug:
            yield debug


def test_requires_live_project_and_bounds():
    bare = RustDOSRewindMixin()
    bare.closed = False
    with pytest.raises(ValueError, match="project database"):
        bare.rewind_start()
    for options in ({"max_steps": 129}, {"max_bytes": False}, {"max_steps": 0}):
        with pytest.raises(ValueError, match="must be in"):
            bare.rewind_start(**options)


@pytest.mark.parametrize("live", [False, True], indirect=True)
def test_native_rewind_branches_retain_cost(live):
    assert not live.rewind_status()["active"]
    history = live.rewind_start(max_steps=4)
    assert history["instruction_completion"] == "unknown" and not history["disk_restore"]
    result = live.rewind_record(3)
    assert result["cursor"] == result["recorded_count"] == 3
    assert [r["before_pc"]["offset"] for r in result["records"]] == ["0x100", "0x101", "0x102"]
    assert live.registers()["ip"] == "0103"
    restored = live.rewind(2)
    assert restored["target_checkpoint"] == result["records"][1]["checkpoint"]
    assert restored["cursor"] == 1
    cpu = live.registers()
    assert (cpu["ip"], cpu["ax"], cpu["bx"], cpu["cx"]) == ("0101", "0001", "0000", "0000")
    branch = live.rewind_record()
    history = branch["history"]
    assert history["captures_used"] == 4 and history["retained_steps"] == 2
    records = result["records"] + branch["records"]
    assert history["state_bytes_used"] == sum(r["checkpoint"]["size"] for r in records)
    artifacts = live.project.debug_artifacts(run=live.run_id)["artifacts"]
    assert len({r["checkpoint"]["artifact"] for r in records}) == 4
    assert len(artifacts) == 8
    for record in records:
        raw = live.project.db.execute("SELECT data FROM debug_artifacts WHERE id=?",
                                      (record["trace_artifact"],)).fetchone()
        trace = json.loads(raw["data"])
        assert trace["complete"] and len(trace["events"]) == 1
        assert int(trace["events"][0]["eip"], 16) == int(record["before_pc"]["offset"], 16)
    with pytest.raises(ValueError, match="capture budget"):
        live.rewind_record()
    assert live.rewind(2)["cursor"] == 0
    assert live.registers()["ax"] == "0000"
    live.save_state()
    assert live.rewind_status()["valid"]
    live.step()
    assert not live.rewind_status()["valid"]


def test_changed_mount_blocks_restore_and_record(live):
    live.rewind_start()
    live.rewind_record()
    changed = live.game_dir / "SLOT.SAV"
    changed.write_bytes(b"a")
    with pytest.raises(RustDOSStateConflict):
        live.rewind()
    assert not live.rewind_status()["valid"]
    assert live.registers()["ip"] == "0101" and changed.read_bytes() == b"a"
    live.rewind_start()
    live.rewind_record()
    changed.write_bytes(b"b")
    with pytest.raises(ValueError, match="Mounted game files changed"):
        live.rewind_record()
    assert not live.rewind_status()["valid"]
    assert live.registers()["ip"] == "0102" and changed.read_bytes() == b"b"


def test_uncertain_trace_and_small_budget_invalidate(live, monkeypatch):
    live.rewind_start(max_bytes=1)
    with pytest.raises(ValueError, match="byte budget"):
        live.rewind_record()
    assert not live.rewind_status()["valid"] and live.registers()["ip"] == "0100"
    live.rewind_start()
    query = live.probe.trace_query

    def wrong_fetch(**options):
        page = query(**options)
        page["entries"][0]["eax"] = "00010000"
        return page

    monkeypatch.setattr(live.probe, "trace_query", wrong_fetch)
    with pytest.raises(ValueError, match="fetch differs"):
        live.rewind_record()
    status = live.rewind_status()
    assert not status["valid"] and status["captures_used"] == 1 and not status["available_back"]
    with pytest.raises(ValueError, match="No valid"):
        live.rewind()


def test_failed_restore_readback_closes_guest(live, monkeypatch):
    live.rewind_start()
    live.rewind_record()
    load = live.load_state

    def unexpected_step(*args, **kwargs):
        result = load(*args, **kwargs)
        live.step()
        return result

    monkeypatch.setattr(live, "load_state", unexpected_step)
    with pytest.raises(ValueError, match="CPU readback"):
        live.rewind()
    assert live.closed and not live.rewind_status()["valid"]
