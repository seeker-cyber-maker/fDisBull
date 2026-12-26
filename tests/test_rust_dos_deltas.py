"""Real native Rust-DOS partial rewind, freeze, and full-anchor recovery."""

import os

import pytest

from fdisbull.project import Project


RANGES = [{"address": "1000:0120", "length": 8}]


@pytest.fixture
def live(tmp_path, request):
    if not os.environ.get("RUST_DOS_BIN"):
        pytest.skip("requires RUST_DOS_BIN")
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "DELTA.COM"
    # MOV AX,FFFF / INC AX / MOV AX,1234 / MOV [0120h],AX / INC AX / loop
    binary.write_bytes(bytes.fromhex("b8ffff 40 b83412 a32001 40 ebfa") + bytes(48))
    with Project.create(tmp_path / "test.fdb", binary, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos",
                              deterministic=getattr(request, "param", False)) as session:
            yield session


def observed(session):
    regs = session.registers()
    return (regs["eax"], regs["eflags"], regs["eip"], session.memory(**RANGES[0])["hex"])


@pytest.mark.parametrize("live", [True, False], indirect=True)
def test_frozen_delta_rewind_and_recovery(live):
    initial = observed(live)
    started = live.cpu_delta_start(RANGES, max_steps=5)
    assert started["instruction_completion"] == "unknown"
    assert not started["devices_restored"] and not started["disk_restore"]
    live.cpu_delta_record(1)
    middle = observed(live)
    steps = live.cpu_delta_record(4)
    assert steps["history"]["captures_used"] == 5
    assert observed(live)[3].startswith("3412")
    assert [r["changed_bytes"] for r in steps["records"]] == [0, 0, 2, 0]
    result = live.cpu_delta_rewind(4)
    assert result["history"]["frozen"] and not result["execution_allowed"]
    assert observed(live) == middle
    for command in (live.step, live.run, live.save_state, live.screenshot,
                    lambda: live.trace(count=2), lambda: live.keyboard_press("a"),
                    lambda: live.frame_inputs([dict(key="a", pressed=True)]),
                    lambda: live.layers([]),
                    lambda: live.write_registers({"ax": {"expected": "ffff", "value": 0}}),
                    lambda: live.write_memory("1000:0120", "01", expected_hex="00"),
                    lambda: live.cpu_delta_start(RANGES), lambda: live.cpu_delta_record()):
        with pytest.raises(ValueError):
            command()
        assert not live.closed and observed(live) == middle
    live.cpu_delta_rewind()
    assert observed(live) == initial
    artifacts = live.project.debug_artifacts(run=live.run_id)["artifacts"]
    assert len([r for r in artifacts if r["kind"] == "state"]) == 1
    recovered = live.cpu_delta_recover()
    assert recovered["full_native_anchor_loaded"] and not recovered["history"]["frozen"]
    assert recovered["anchor"]["artifact"] == started["anchor"]["artifact"]
    assert observed(live) == initial
    live.step()
    assert observed(live) == middle


def test_experimental_preservation_and_ordinary_anchor_recovery(live):
    anchor = live.cpu_delta_start(RANGES)["anchor"]
    live.cpu_delta_record(4)
    policy = {"name": "preserve only store", "preserve_memory": [dict(RANGES[0], length=2)],
              "allow_partial_resume": True}
    branch = live.cpu_delta_rewind(4, policy=policy)
    assert not branch["history"]["valid"]
    assert branch["execution_allowed"] and not branch["resume_safe"]
    assert observed(live)[2:] == ("00000100", "3412000000000000")
    assert live.step()["completed"]
    derived = live.save_state("mixed.sav")
    assert derived["metadata"]["delta_experiment"] == branch["experiment"]
    live.load_anchor_stone(anchor["artifact"])
    assert live.cpu_delta_status()["experiment"] is None
    assert observed(live)[3] == "00" * 8
    live.load_state(derived["artifact"])
    assert live.cpu_delta_status()["experimental_resume"]


def test_unobserved_change_in_selected_ram_blocks_rewind(live):
    live.cpu_delta_start(RANGES)
    live.cpu_delta_record()
    guard = live.probe.before_mutation
    try:
        # Simulate an out-of-band write to selected RAM that the trace never touched.
        live.probe.before_mutation = None
        live.write_memory("1000:0127", "ff", expected_hex="00")
    finally:
        live.probe.before_mutation = guard
    before = observed(live)
    with pytest.raises(ValueError, match="expected-after"):
        live.cpu_delta_rewind()
    assert not live.cpu_delta_status()["valid"] and observed(live) == before
    live.cpu_delta_recover()
    assert observed(live)[3] == "00" * 8


def test_unrecorded_call_invalidates_and_disk_drift_keeps_freeze(live):
    live.cpu_delta_start(RANGES)
    live.step()
    assert not live.cpu_delta_status()["valid"]
    anchor = live.cpu_delta_start(RANGES)["anchor"]
    live.cpu_delta_record()
    live.cpu_delta_rewind()
    extra = live.game_dir / "EXTRA.DAT"
    extra.write_bytes(b"new")
    with pytest.raises(ValueError, match="Mounted game files changed"):
        live.cpu_delta_recover()
    with pytest.raises(ValueError, match="unchanged"):
        live.load_state(anchor["artifact"])
    assert live.cpu_delta_status()["frozen"]
    with pytest.raises(ValueError, match="frozen"):
        live.step()
    extra.unlink()
    live.load_state(anchor["artifact"])
    assert live.step()["completed"]


def test_uncertain_register_write_after_ram_restore_reaps(live, monkeypatch):
    live.cpu_delta_start(RANGES)
    live.cpu_delta_record(4)

    def fail(write_seq, values):
        assert observed(live)[3] == "00" * 8
        raise ValueError("injected write failure")

    monkeypatch.setattr(live, "_checked_cpu_write", fail)
    with pytest.raises(ValueError, match="injected write failure"):
        live.cpu_delta_rewind(4)
    assert live.closed and not live.cpu_delta_status()["valid"]


def test_script_recovery_route(live):
    initial = observed(live)
    report = live.script({"format": "fdisbull-script-1", "backend": "rust-dos", "steps": [
        {"op": "delta-start", "ranges": RANGES},
        {"op": "delta-record", "count": 2},
        {"op": "delta-rewind"},
        {"op": "delta-recover"},
    ]})
    assert report["ok"], report["error"]
    assert observed(live) == initial


def test_full_layered_state_can_thaw_delta_freeze(live):
    original = live.save_state()
    layer = live.layer_patch("test", "1000:0120", expected_hex="0000", data_hex="aabb")
    layered = live.save_state()
    live.load_state(original["artifact"])
    live.cpu_delta_start(RANGES)
    live.cpu_delta_record()
    live.cpu_delta_rewind()
    assert live.cpu_delta_status()["frozen"]
    live.load_state(layered["artifact"])
    assert not live.cpu_delta_status()["frozen"]
    assert live.layers()["active"] == [layer["layer"]]
    assert observed(live)[3].startswith("aabb")
    live.layers([])
    assert observed(live)[3].startswith("0000")
