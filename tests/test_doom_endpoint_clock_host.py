import pytest

from tests.support.doom_endpoint_clock import (
    TICRATE,
    NOMINAL_MS_PER_TIC,
    PER_TIC_TOLERANCE_MS,
    validate_observation,
    summarize,
    receipt,
)


def make_obs(backend, start, end, start_clock, end_clock, delta=0, atomic=True, endpoint_kind="pre-increment source stop", unit=None):
    if unit is None:
        unit = "QEMU_CLOCK_VIRTUAL_nanoseconds" if backend == "qemu-dos" else "PIC_Ticks_milliseconds"
    return {
        "backend": backend,
        "start_tic": start,
        "end_tic": end,
        "engine_clock": {"unit": unit, "start": start_clock, "end": end_clock},
        "bda": {"delta": delta},
        "endpoint_kind": endpoint_kind,
        "endpoint_atomicity": {"atomic": atomic},
    }


def test_64_tic_phase_artifact():
    q = make_obs("qemu-dos", 0, 64, 0, 1_828_571_428)
    d = make_obs("dosbox", 0, 64, 0, 1829)
    s = summarize(q, d)
    assert s["classification"] == "endpoint_phase_artifact"
    assert s["span_ticks"] == 64


def test_dosbox_rate_difference():
    q = make_obs("qemu-dos", 0, 64, 0, 1_828_571_428)
    d = make_obs("dosbox", 0, 64, 0, 2000)
    s = summarize(q, d)
    assert s["classification"] == "execution_rate_difference"


def test_qemu_off_nominal_inconclusive():
    q = make_obs("qemu-dos", 0, 64, 0, 2_000_000_000)
    d = make_obs("dosbox", 0, 64, 0, 1829)
    s = summarize(q, d)
    assert s["classification"] == "inconclusive"


def test_mismatched_span_rejected():
    q = make_obs("qemu-dos", 0, 64, 0, 1_828_571_428)
    d = make_obs("dosbox", 0, 65, 0, 1829)
    with pytest.raises(ValueError):
        summarize(q, d)


def test_mismatched_start_rejected():
    q = make_obs("qemu-dos", 1, 65, 0, 1_828_571_428)
    d = make_obs("dosbox", 0, 64, 0, 1829)
    with pytest.raises(ValueError):
        summarize(q, d)


def test_clock_regression_rejected():
    q = make_obs("qemu-dos", 0, 64, 5, 1)
    with pytest.raises(ValueError):
        validate_observation(q)


def test_wrong_unit_rejected():
    q = make_obs("qemu-dos", 0, 64, 0, 1_828_571_428, unit="PIC_Ticks_milliseconds")
    with pytest.raises(ValueError):
        validate_observation(q)


def test_nonatomic_rejected():
    q = make_obs("qemu-dos", 0, 64, 0, 1_828_571_428, atomic=False)
    with pytest.raises(ValueError):
        validate_observation(q)


def test_wrong_endpoint_kind_rejected():
    q = make_obs("qemu-dos", 0, 64, 0, 1_828_571_428, endpoint_kind="post")
    with pytest.raises(ValueError):
        validate_observation(q)


def test_empty_receipt_hash_rejected():
    q = make_obs("qemu-dos", 0, 64, 0, 1_828_571_428)
    d = make_obs("dosbox", 0, 64, 0, 1829)
    with pytest.raises(ValueError):
        receipt("", "abc", q, d)
    with pytest.raises(ValueError):
        receipt("abc", "", q, d)


def test_receipt_shape():
    q = make_obs("qemu-dos", 0, 64, 0, 1_828_571_428)
    d = make_obs("dosbox", 0, 64, 0, 1829)
    r = receipt("src", "run", q, d)
    assert r["format"] == "fdisbull-doom-endpoint-clock-comparison-1"
    assert r["limits"] == "engine-local clocks; no shared clock claim; endpoints are pre-increment source stops"
