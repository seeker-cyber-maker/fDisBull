"""Contract checks for Rust-DOS watch requests and near-return evidence."""

from copy import deepcopy

import pytest

from fdisbull.z_rust_return import return_evidence
from fdisbull.z_rust_watch_options import check_capture, check_watch


LAST_CALL = 0xFFFFFFFF - 5
ARM = dict(op="arm", name="probe", callsites=[0, LAST_CALL], code_selector=1)
CAPTURE = dict(name="probe", callsite=LAST_CALL, code_selector=65535)


def test_valid_requests_preserve_inputs():
    assert check_watch() is None
    assert check_watch("cancel") is None
    params = dict(ARM, name="x" * 128, callsites=tuple(range(16)),
                  qualification_guest_ms=60000, argument_registers=["EAX", "ebx", "ECX",
                                                                   "EdX", "esi", "edi", "ebp"],
                  replace=False, execute=True, continuation_steps=32, argument_bytes=256,
                  stack_bytes=16384, timeout_ms=600000, guest_ms=3600000)
    original = deepcopy(params)
    assert check_watch(**params) is None
    assert params == original
    assert check_watch(**ARM, qualification_guest_ms=0) is None
    assert check_watch("finish", execute=False, continuation_steps=0, argument_registers=None) is None
    assert check_capture(**CAPTURE, argument_registers=("eax",), argument_bytes=1,
                         stack_bytes=32, timeout_ms=1, guest_ms=1) is None


@pytest.mark.parametrize("op", ["status", "cancel", "finish"])
@pytest.mark.parametrize("field", ["name", "callsites", "code_selector", "qualification_guest_ms", "unknown"])
def test_restricted_operations(op, field):
    with pytest.raises(ValueError, match=field):
        check_watch(op, **{field: ARM.get(field, 0)})


@pytest.mark.parametrize("field, values", [
    ("op", [None, [], {}, "resume"]),
    ("name", ["", "  ", "n" * 129, {}, ["x"]]),
    ("callsites", [None, {}, [], list(range(17)), [1, 1], [False], [1.0], [-1],
                   [LAST_CALL + 1], [[1]], [{}]]),
    ("qualification_guest_ms", [True, -1, 60001, {}]),
])
def test_arm_errors(field, values):
    for value in values:
        with pytest.raises(ValueError, match=field):
            check_watch(**{**ARM, field: value})


@pytest.mark.parametrize("value", [False, 0.0, -1, LAST_CALL + 1, {}, [0], None])
def test_capture_needs_single_nonwrapping_callsite(value):
    with pytest.raises(ValueError, match="callsite"):
        check_capture(**dict(CAPTURE, callsite=value))


@pytest.mark.parametrize("validate, base", [(check_watch, ARM), (check_capture, CAPTURE),
                                             (check_watch, {"op": "finish"})])
@pytest.mark.parametrize("field, values", [
    ("replace", [0, 1, None]), ("execute", [0, 1, {}]),
    ("argument_registers", ["eax", {}, [], ["eax", "EaX"], ["esp"], [[]], [{}], [True]]),
    ("argument_bytes", [0, 257]), ("stack_bytes", [31, 16385]),
    ("continuation_steps", [-1, 33]), ("guest_ms", [0, 3600001]),
    ("timeout_ms", [0, 600001]), ("extra", [None]),
])
def test_common_options(validate, base, field, values):
    invalid = values if field in ("replace", "execute") else [*values, True, 32.0, {}, [1]]
    for value in invalid:
        with pytest.raises(ValueError, match=field):
            validate(**base, **{field: value})


@pytest.mark.parametrize("validate, base", [(check_watch, ARM), (check_capture, CAPTURE)])
def test_selector_and_execution_constraints(validate, base):
    for value in (True, 0, 65536, 1.0, [], {}):
        with pytest.raises(ValueError, match="code_selector"):
            validate(**dict(base, code_selector=value))
    with pytest.raises(ValueError, match="continuation_steps"):
        validate(**base, execute=False, continuation_steps=1)
    if validate is check_capture:
        with pytest.raises(ValueError, match="qualification_guest_ms"):
            validate(**base, qualification_guest_ms=0)


@pytest.fixture
def pair():
    before = dict(run="private-run", cpu_mode="protected", code_bits=32, flags=0x202,
                  ip=LAST_CALL, esp=0xffffffff, icount=100, state_seq=20,
                  segments=dict(cs=65535, ds=1, es=2, fs=0, gs=3, ss=4))
    after = dict(deepcopy(before), ip=0xffffffff, icount=107, state_seq=23, extra=True)
    after["segments"]["extra"] = 42
    return before, after


def test_exact_return_and_latest_counts(pair):
    before, after = pair
    for count in (107, 2**64 + 5):
        after["icount"] = count
        original = deepcopy(pair)
        assert return_evidence(before, after, 0xffffffff) == dict(
            return_address_matches=True, returned_stack_matches=True,
            returned_segments_match=True, retired_instructions=count - 100)
        assert pair == original


@pytest.mark.parametrize("field", ["ip", "esp", "cs", "ds", "es", "fs", "gs", "ss"])
def test_independent_return_signals(pair, field):
    before, after = pair
    target = after if field in ("ip", "esp") else after["segments"]
    target[field] ^= 1
    result = return_evidence(before, after, 0xffffffff)
    assert result["return_address_matches"] is (field != "ip")
    assert result["returned_stack_matches"] is (field != "esp")
    assert result["returned_segments_match"] is (field in ("ip", "esp"))


@pytest.mark.parametrize("field, value", [
    ("run", "other-private-run"), ("icount", 100), ("icount", 99),
    ("state_seq", 20), ("state_seq", 19),
])
def test_owner_and_progress(pair, field, value):
    before, after = pair
    with pytest.raises(ValueError, match=field) as exc:
        return_evidence(before, dict(after, **{field: value}), 0xffffffff)
    assert "private-run" not in str(exc.value)


@pytest.mark.parametrize("side", [0, 1])
def test_malformed_snapshots(pair, side):
    for bad in (None, [], True, "private-run"):
        args = list(pair)
        args[side] = bad
        with pytest.raises(ValueError):
            return_evidence(*args, 0xffffffff)
    for field, values in {
        "run": ["  "], "cpu_mode": ["real"], "code_bits": [16, 32.0],
        "flags": [0x202 | (1 << 17), -1, 2**32], "ip": [-1, 2**32],
        "esp": [-1, 2**32], "segments": [{}], "icount": [-1], "state_seq": [-1],
        "cs": [-1, 65536], "ss": [65536],
    }.items():
        for value in [*values, None, True, [], {"private-run": []}]:
            args = deepcopy(pair)
            target = args[side]["segments"] if field in ("cs", "ss") else args[side]
            if value is None:
                del target[field]
            else:
                target[field] = value
            with pytest.raises(ValueError) as exc:
                return_evidence(*args, 0xffffffff)
            assert "private-run" not in str(exc.value)


@pytest.mark.parametrize("address", [True, [], {}, None, -1, 2**32, 0xfffffffe, 4294967295.0])
def test_invalid_return_address(pair, address):
    with pytest.raises(ValueError):
        return_evidence(*pair, address)


def test_wrapped_return_is_invalid_even_when_ip_matches(pair):
    before, after = pair
    with pytest.raises(ValueError):
        return_evidence(dict(before, ip=LAST_CALL + 1), dict(after, ip=0), 0)
