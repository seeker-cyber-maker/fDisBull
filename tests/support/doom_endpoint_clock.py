"""Host-side validation and comparison helpers for Doom endpoint clock observations."""
from __future__ import annotations

TICRATE = 35
NOMINAL_MS_PER_TIC = 1000.0 / TICRATE
PER_TIC_TOLERANCE_MS = 1.0


def _require_int(value, label):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{label} must be int")


def validate_observation(obs):
    if not isinstance(obs, dict):
        raise ValueError("observation must be dict")
    backend = obs.get("backend")
    if backend not in ("qemu-dos", "dosbox"):
        raise ValueError("invalid backend")
    start_tic = obs.get("start_tic")
    end_tic = obs.get("end_tic")
    _require_int(start_tic, "start_tic")
    _require_int(end_tic, "end_tic")
    if not (end_tic > start_tic):
        raise ValueError("end_tic must be > start_tic")

    clock = obs.get("engine_clock")
    if not isinstance(clock, dict):
        raise ValueError("engine_clock must be dict")
    unit = clock.get("unit")
    expected_unit = "QEMU_CLOCK_VIRTUAL_nanoseconds" if backend == "qemu-dos" else "PIC_Ticks_milliseconds"
    if unit != expected_unit:
        raise ValueError("wrong clock unit")
    cstart = clock.get("start")
    cend = clock.get("end")
    _require_int(cstart, "engine_clock.start")
    _require_int(cend, "engine_clock.end")
    if not (cend > cstart):
        raise ValueError("engine_clock end must be > start")

    bda = obs.get("bda")
    if not isinstance(bda, dict):
        raise ValueError("bda must be dict")
    delta = bda.get("delta")
    _require_int(delta, "bda.delta")
    if delta < 0:
        raise ValueError("bda delta must be non-negative")

    if obs.get("endpoint_kind") != "pre-increment source stop":
        raise ValueError("wrong endpoint_kind")

    atomicity = obs.get("endpoint_atomicity")
    if not isinstance(atomicity, dict) or atomicity.get("atomic") is not True:
        raise ValueError("endpoint not atomic")

    return None


def summarize(qemu_obs, dosbox_obs):
    validate_observation(qemu_obs)
    validate_observation(dosbox_obs)
    if qemu_obs["start_tic"] != dosbox_obs["start_tic"]:
        raise ValueError("start_tic mismatch")
    qspan = qemu_obs["end_tic"] - qemu_obs["start_tic"]
    dspan = dosbox_obs["end_tic"] - dosbox_obs["start_tic"]
    if qspan != dspan:
        raise ValueError("span mismatch")

    span = qspan
    qdur = (qemu_obs["engine_clock"]["end"] - qemu_obs["engine_clock"]["start"]) / 1_000_000.0
    ddur = float(dosbox_obs["engine_clock"]["end"] - dosbox_obs["engine_clock"]["start"])
    qper = qdur / span
    dper = ddur / span
    qdelta = qper - NOMINAL_MS_PER_TIC
    ddelta = dper - NOMINAL_MS_PER_TIC

    if abs(qdelta) <= PER_TIC_TOLERANCE_MS and abs(ddelta) <= PER_TIC_TOLERANCE_MS:
        classification = "endpoint_phase_artifact"
    elif ddelta > PER_TIC_TOLERANCE_MS and abs(qdelta) <= PER_TIC_TOLERANCE_MS:
        classification = "execution_rate_difference"
    else:
        classification = "inconclusive"

    interpretation_limit = "engine-local clocks; no shared clock claim; endpoints are pre-increment source stops"

    return {
        "span_ticks": span,
        "nominal_ms_per_tic": NOMINAL_MS_PER_TIC,
        "qemu": {
            "duration_ms": qdur,
            "per_tic_ms": qper,
            "nominal_delta_ms_per_tic": qdelta,
        },
        "dosbox": {
            "duration_ms": ddur,
            "per_tic_ms": dper,
            "nominal_delta_ms_per_tic": ddelta,
        },
        "classification": classification,
        "tolerance_ms_per_tic": PER_TIC_TOLERANCE_MS,
        "interpretation_limit": interpretation_limit,
    }


def receipt(source_sha256, runtime_sha256, qemu_obs, dosbox_obs):
    if not source_sha256:
        raise ValueError("missing source hash")
    if not runtime_sha256:
        raise ValueError("missing runtime hash")
    summary = summarize(qemu_obs, dosbox_obs)
    interpretation_limit = summary["interpretation_limit"]
    return {
        "format": "fdisbull-doom-endpoint-clock-comparison-1",
        "source_sha256": source_sha256,
        "runtime_sha256": runtime_sha256,
        "qemu_obs": qemu_obs,
        "dosbox_obs": dosbox_obs,
        "summary": summary,
        "limits": interpretation_limit,
    }
