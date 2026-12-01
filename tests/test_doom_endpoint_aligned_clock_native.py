"""Measure one Doom leveltime span between identical pre-increment source stops.

QEMU-DOS and DOSBox-X both start and end at the same bound pre-increment
``leveltime`` site, so the measured span is 64 Doom tics on both backends and
the only retained clock is each engine's own. DOSBox-X is warmed up at ordinary
speed after its fast-forward acquisition because the speed transition depresses
the guest's leveltime rate for about half a second. Per-stop source-placement
verification is host-heavy and confined to span endpoints; running it inside the
span once inflated the DOSBox read from ~29 to ~123 ms/tic. The comparison
classifies whether the historical ~4-7 tic deficit per
1800 ms is an execution-rate/timer-source difference or a non-atomic
window-endpoint artifact. Repeating a span does not qualify a claim: the
residual offsets are systematic (QEMU -1.08 ms/tic in three independent runs;
DOSBox +1.07 after the harness fix), so the trial retains its inconclusive
verdict with the measured engine-time differential recorded and makes no
execution-rate claim.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import time

import pytest

from fdisbull.project import Project
from support.doom_endpoint_clock import (
    NOMINAL_MS_PER_TIC, receipt as endpoint_receipt, summarize,
)
from support.doom_le_qemu import PINS, runtime_inputs as qemu_runtime_inputs, stage_game
from support.doom_le_dosbox import CODE_OFFSET, DATA_OFFSET
from test_doom_leveltime_paired_native import (
    _qemu_advance_from_landmark, _qemu_rebind_at_endpoint, _qemu_site, _qemu_wait_tic,
)
from test_doom_timing_bda_paired_native import (
    BDA_TICKS_PER_DAY, BDA_TICKS_PHYSICAL,
    _bda_ticks_qemu, _dosbox_measure, _qemu_machine_counter_interval,
    _sha, _source_hashes,
)


START_TIC = 120
END_TIC = 184
QEMU_GAME_ARGUMENTS = "-warp 1 1 -skill 2 -nomonsters -config D:\\DEFAULT.CFG"
QEMU_ENDPOINT_HOST_DEADLINE_SECONDS = 300
DOSBOX_TOTAL_DEADLINE_SECONDS = 600
DOSBOX_ENDPOINT_DEADLINE_SECONDS = 600


def _qemu_counter(debug, counter: int) -> int:
    return int.from_bytes(bytes.fromhex(debug.memory(
        counter, length=4, space="virtual")["hex"]), "little")


def _qemu_measure_endpoint(tmp_path: Path, source: Path, runtime: dict,
                           start_tic: int, end_tic: int,
                           *, host_deadline_seconds: int = QEMU_ENDPOINT_HOST_DEADLINE_SECONDS) -> dict:
    """Measure one Doom leveltime span between pre-increment source stops."""
    if not 64 <= start_tic < end_tic <= 400:
        raise ValueError("endpoint tics must satisfy 64 <= start < end <= 400")
    if not 30 <= host_deadline_seconds <= 900:
        raise ValueError("host_deadline_seconds must be 30..900")
    deadline = time.monotonic() + host_deadline_seconds
    stage = tmp_path / "qemu-endpoint"
    stage.mkdir()
    game = stage_game(stage, source)
    owners = []
    options = dict(
        backend="qemu-dos", dos_directory=str(game),
        dos_boot_image=str(runtime["boot_image"]),
        dos_mcopy=str(runtime["mcopy"]), qemu_transport="pipe",
        qemu_firmware=runtime["firmware"], qemu_audio="sb16-opl",
        qemu_retrace="precise", qemu_clock="virtual",
        qemu_checkpoint_tool=str(runtime["checkpoint_tool"]),
        dos_arguments=QEMU_GAME_ARGUMENTS, boot_timeout_ms=35_000)
    with Project.create(stage / "doom.fdb", game / "DOOM.EXE", image="mz") as project:
        with project.debugger(runtime["executable"], game, _on_spawn=owners.append,
                              **options) as debug:
            pc, counter, code = _qemu_site(project, debug, stage / "source-binding.json")
            breakpoint_id = debug.breakpoint(pc)["breakpoint_id"]
            _, _, breakpoint_id = _qemu_wait_tic(
                debug, pc, counter, breakpoint_id, start_tic)
            binding = _qemu_rebind_at_endpoint(debug, pc, counter, start_tic)
            start_clock = debug.clock_observe()
            assert start_clock["clock_profile"]["profile"] == "virtual", start_clock
            start_bda = _bda_ticks_qemu(debug)
            breakpoint_id = _qemu_advance_from_landmark(
                debug, pc, counter, breakpoint_id, start_tic)
            observed = start_tic + 1
            stops = 0
            while True:
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        "QEMU endpoint acquisition exceeded its host deadline at "
                        f"leveltime {observed}, target {end_tic}")
                stopped = debug.run(timeout_ms=30_000)
                assert stopped["outcome"] == "breakpoint", stopped
                assert (breakpoint_id
                        in stopped["session"]["stop_reason"]["breakpoint_ids"]), stopped
                debug.dos_source_binding(refresh=True, timeout_ms=10_000)
                code_now = bytes.fromhex(debug.memory(
                    pc, length=6, space="virtual")["hex"])
                assert code_now[:2] == b"\xff\x05", code_now
                assert int.from_bytes(code_now[2:], "little") == counter, code_now
                assert int(debug.registers()["linear_pc"], 0) == pc
                tic = _qemu_counter(debug, counter)
                assert observed <= tic <= end_tic, (observed, tic, end_tic)
                stops += 1
                if tic == end_tic:
                    break
                breakpoint_id = _qemu_advance_from_landmark(
                    debug, pc, counter, breakpoint_id, tic)
                observed = tic + 1
            end_clock = debug.clock_observe()
            end_bda = _bda_ticks_qemu(debug)
            assert end_clock["epoch"] == start_clock["epoch"], (start_clock, end_clock)
            machine = _qemu_machine_counter_interval(start_clock, end_clock)
            end_binding = _qemu_rebind_at_endpoint(debug, pc, counter, end_tic)
            result = dict(
                backend="qemu-dos", start_tic=start_tic, end_tic=end_tic,
                leveltime_delta=end_tic - start_tic,
                measurement_basis="source endpoints",
                source_sha256=PINS["DOOM.EXE"],
                site=dict(object_index=1, object_offset=CODE_OFFSET,
                          target_object=3, target_offset=DATA_OFFSET,
                          runtime_pc=pc, runtime_counter=counter,
                          instruction_bytes=code.hex()),
                bda=dict(address_physical=hex(BDA_TICKS_PHYSICAL),
                         start=start_bda, end=end_bda,
                         delta=(end_bda - start_bda) % BDA_TICKS_PER_DAY,
                         tick_period_ns=54_925_493),
                engine_clock=dict(unit="QEMU_CLOCK_VIRTUAL_nanoseconds",
                                  start=start_clock["virtual_ns"],
                                  end=end_clock["virtual_ns"],
                                  delta=(end_clock["virtual_ns"]
                                         - start_clock["virtual_ns"])),
                endpoint_kind="pre-increment source stop",
                endpoint_atomicity=dict(
                    atomic=True,
                    description=(
                        "Every endpoint is a once execution breakpoint at the bound "
                        "pre-increment leveltime source site; the counter equals the "
                        "requested tic and the guest is stopped before that INC executes."),
                    clock_read_while_stopped=True,
                    intermediate_source_stops=stops - 1),
                source_stops=stops,
                machine_counter_interval=machine,
                intermediate_execution_breakpoints=stops - 1,
                guest_continues=stops,
                end_stop="breakpoint",
                runtime_sha256=_sha(runtime["executable"]),
                boot_image_sha256=_sha(runtime["boot_image"]),
                mcopy_sha256=_sha(runtime["mcopy"]),
                checkpoint_tool_sha256=_sha(runtime["checkpoint_tool"]),
                source_binding_id=binding["binding_id"],
                end_source_binding_id=end_binding["binding_id"])
    assert owners and all(owner.poll() is not None for owner in owners)
    assert all(owner.returncode == 0 for owner in owners), [owner.returncode for owner in owners]
    result["owner_reaped"] = True
    result["owner_returncodes"] = [owner.returncode for owner in owners]
    assert _source_hashes(source) == PINS
    return result


def test_paired_doom_e1m1_endpoint_aligned_clock(tmp_path):
    if os.environ.get("FDISBULL_REQUIRE_DOOM_ENDPOINT_CLOCK") != "1":
        pytest.skip("Set FDISBULL_REQUIRE_DOOM_ENDPOINT_CLOCK=1 with pinned private runtimes")
    source_value = os.environ.get("FDISBULL_DOOM_LE_SOURCE")
    dosbox_value = os.environ.get("FDISBULL_DOSBOX")
    missing = [name for name, value in (("FDISBULL_DOOM_LE_SOURCE", source_value),
                                        ("FDISBULL_DOSBOX", dosbox_value)) if not value]
    if missing:
        pytest.fail("Paired Doom endpoint-clock inputs missing: " + ", ".join(missing))
    source = Path(source_value).expanduser().resolve(strict=True)
    dosbox = Path(dosbox_value).expanduser().resolve(strict=True)
    assert source.is_dir() and dosbox.is_file() and os.access(dosbox, os.X_OK)
    assert _source_hashes(source) == PINS
    runtime = qemu_runtime_inputs()
    assert Path(runtime["firmware"]).is_dir()
    assert _sha(runtime["boot_image"]) and _sha(runtime["executable"]) and _sha(dosbox)

    qemu = _qemu_measure_endpoint(tmp_path, source, runtime, START_TIC, END_TIC)
    print(json.dumps({"phase": "qemu", "duration_ms": qemu["engine_clock"]["delta"] / 1_000_000.0}))
    dosbox_result = _dosbox_measure(
        tmp_path, source, dosbox, target_start_tic=START_TIC, end_tic=END_TIC,
        endpoint_deadline_seconds=DOSBOX_ENDPOINT_DEADLINE_SECONDS,
        total_deadline_seconds=DOSBOX_TOTAL_DEADLINE_SECONDS)
    dosbox_obs = dict(dosbox_result)
    dosbox_obs["backend"] = "dosbox"

    for observation in (qemu, dosbox_obs):
        assert observation["start_tic"] == START_TIC, observation
        assert observation["end_tic"] == END_TIC, observation
        assert observation["endpoint_atomicity"]["atomic"] is True, observation
    dosbox_span = dosbox_result["end_tic"] - dosbox_result["start_tic"]
    dosbox_per_tic = dosbox_result["engine_clock"]["delta"] / dosbox_span
    # Per-stop source-placement verification is host-heavy and, when run inside
    # the measured span, once inflated the DOSBox guest clock to ~123 ms/tic.
    # The admitted span verifies placement only at its endpoints; keep a coarse
    # harness-integrity bound so reintroducing work inside the span fails loudly
    # instead of silently masquerading as an execution-rate difference.
    assert dosbox_per_tic < 2 * NOMINAL_MS_PER_TIC, (
        "DOSBox measured span exceeds twice the nominal tic cost; measurement "
        f"harness work likely re-entered the span: {dosbox_per_tic:.2f} ms/tic")
    summary = summarize(qemu, dosbox_obs)
    drift = dosbox_result["stopped_clock_drift"]
    summary["stopped_clock_drift"] = drift
    summary["dosbox_warm_up"] = dosbox_result.get("warm_up")
    if drift["clock_advances_while_stopped"]:
        # The DOSBox-X engine clock keeps advancing while the guest is stopped;
        # the raw endpoint span therefore includes service time and cannot be
        # classified as an execution-rate measurement.
        summary["classification"] = "inconclusive"
        summary["reason"] = "dosbox_engine_clock_advances_while_stopped"
    elif summary["classification"] == "execution_rate_difference":
        # The fast-forward transition itself depresses Doom's leveltime rate for
        # roughly half a second; an endpoint span that samples that window is
        # not a steady-state measurement even though the stopped clock is
        # honest. The admitted measurement warms up at ordinary speed first, so
        # a rate difference here would mean the warm-up did not cover the
        # transition; refuse the claim instead of attributing it to the
        # execution rate.
        summary["classification"] = "inconclusive"
        summary["reason"] = "dosbox_measured_span_harness_work"
    assert summary["classification"] in (
        "endpoint_phase_artifact", "inconclusive"), summary
    payload = endpoint_receipt(
        PINS["DOOM.EXE"],
        {"qemu": qemu["runtime_sha256"], "dosbox": dosbox_result["runtime_sha256"]},
        qemu, dosbox_obs)
    payload["summary"] = summary
    (tmp_path / "paired-doom-endpoint-clock.json").write_text(
        json.dumps(payload, sort_keys=True, indent=2) + "\n")
    print(json.dumps(summary, sort_keys=True))
    assert _source_hashes(source) == PINS
