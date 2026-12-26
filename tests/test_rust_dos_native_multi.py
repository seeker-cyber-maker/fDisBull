"""An ordered set of native ranges must describe one instruction and one live stop."""
import os
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from fdisbull.rust_dos_access import RustDOSAccessMixin
from fdisbull.rust_dos_backend import RustDOSSession
from fdisbull.rust_dos_probe import RustDOSProbeError
from test_rust_dos_layers import machine
from test_rust_dos_native_range import case as case


NATIVE = os.environ.get("FDISBULL_NATIVE_RUST_DOS_BIN")
STOCK = os.environ.get("RUST_DOS_BIN")
REFERENCE = os.environ.get("FDISBULL_DOSBOX")
FEATURES = {"run_data_range_v1", "run_data_multi_v1"}


def _group(c):
    c.d._native_feature = FEATURES.__contains__
    c.watch.update(also=[], matches=[dict(index=0, hit=c.hit)])
    for i, (mode, address) in enumerate([("r", 0x10200), ("rw", 0x10201), ("w", 0x10200)], 1):
        span = dict(access=mode, linear=address, length=1)
        c.watch["also"].append(span)
        c.d._access_points[i] = dict(c.point, **span, breakpoint_id=f"access:{i}")
        hit = deepcopy(c.hit)
        hit["transfer"] = hit["first_write" if mode == "w" else "first_read"]
        c.watch["matches"].append(dict(index=i, hit=hit))
    return c.watch["matches"]


def test_overlapping_rmw_coalesces_selected_transfers_in_registration_order(case):
    _group(case)
    result = case.run()
    assert case.d.probe.native_control.call_count == 1
    action, body = case.d.probe.native_control.call_args.args
    assert action == "run_data" and body["also"] == case.watch["also"]
    assert body["linear"] == 0x10201 and body["access"] == "w" and body["max_steps"] == 8
    stop = result["stop_reason"]
    keys = [p["breakpoint_id"] for p in case.d._access_points.values()]
    assert result["breakpoint_id"] == keys[0] and stop["breakpoint_ids"] == keys
    assert stop["data_access"] == stop["data_accesses"][0]
    assert [a["access"] for a in stop["data_accesses"]] == ["w", "r"]
    assert stop["matched_operand_indices"] == dict(zip(keys, [[0], [1], [1], [0]]))


def test_first_match_may_follow_the_primary(case):
    matches = _group(case)
    case.point["linear"] = case.watch["linear"] = 0x10204
    case.watch.update(matches=matches[1:], hit=matches[1]["hit"])
    stop = case.run()["stop_reason"]
    assert stop["breakpoint_ids"] == ["access:1", "access:2", "access:3"]
    assert stop["breakpoint_id"] == "access:1" and stop["data_access"]["access"] == "r"


def test_non_hit_multi_response_has_no_matches(case):
    _group(case)
    case.reply["reason"] = case.stop["reason"] = "data_limit"
    case.watch.update(matches=[], hit=None, max_steps=1)
    result = case.run(requested=1)
    assert result["outcome"] == "step" and result["stop_reason"] is None
    case.d.memory.assert_not_called()


@pytest.mark.parametrize("fault", [
    "missing", "duplicate", "reordered", "negative", "bool", "large", "site", "bytes", "alias", "span",
    "width", "order", "old", "selection", "readback", "miss", "empty", "count", "missing_also", "bool_length",
])
def test_inconsistent_matches_close_once_without_publishing(case, fault):
    matches = _group(case)
    hit = matches[1]["hit"]
    if fault == "missing":
        matches.pop()
    elif fault == "duplicate":
        matches[2]["index"] = 1
    elif fault == "reordered":
        matches[1], matches[2] = matches[2], matches[1]
    elif fault in ("negative", "bool", "large"):
        matches[1]["index"] = {"negative": -1, "bool": True, "large": 4}[fault]
    elif fault == "site":
        hit["cs_ip"] = "1000:0102"
    elif fault == "bytes":
        hit["bytes"] = "90"
    elif fault == "alias":
        case.watch["hit"] = hit
    elif fault == "span":
        case.watch["also"][1]["linear"] += 1
    elif fault == "width":
        hit["first_read"]["width"] = 3
    elif fault == "order":
        hit["first_read"]["order"] = 1
    elif fault == "old":
        # Only the low byte is watched here. The high byte must agree with
        # the first point's pre-instruction snapshot of this same word.
        hit["first_read"].update(before="11 44", changed=True)
    elif fault == "selection":
        hit["transfer"] = hit["first_write"]
    elif fault == "readback":
        case.d.memory.side_effect = [{"hex": "1122"}, {"hex": "1122"}, {"hex": "ffff"}]
    elif fault == "miss":
        case.reply["reason"] = case.stop["reason"] = "request"
    elif fault == "empty":
        case.watch.update(matches=[], hit=None)
    elif fault == "count":
        matches[2]["hit"]["reads"] = 2
    elif fault == "missing_also":
        del case.watch["also"]
    elif fault == "bool_length":
        case.watch["also"][0]["length"] = True
    with pytest.raises(RustDOSProbeError):
        case.run()
    assert case.d.closed
    case.d.probe.native_control.assert_called_once()
    case.d._execution_event.assert_not_called()


def test_shared_budget_capability_and_point_limit():
    d = SimpleNamespace(_access_points={}, _native_feature=FEATURES.__contains__,
                        _access_admit=Mock(), _search_paused=Mock(), _event=Mock(),
                        _access_mapping=lambda *a: ("1000:0200", 0x10200, 0x10200, {}),
                        run_id="run", backend_name="rust-dos")

    def add(access="r", view="native", **kwargs):
        return RustDOSAccessMixin._access_breakpoint.__wrapped__(
            d, "1000:0200", cs=None, access=access, length=1, view=view, **kwargs)

    add(max_steps=17)
    for params in [dict(access="x"), dict(view="instruction"), dict(max_steps=18), dict(max_steps=True)]:
        with pytest.raises(ValueError):
            add(**params)
    d._native_feature = lambda name: name == "run_data_range_v1"
    with pytest.raises(ValueError):
        add()
    d._native_feature = FEATURES.__contains__
    for _ in range(31):
        assert add()["max_steps"] == 17
    with pytest.raises(ValueError, match="32"):
        add()
    assert len(d._access_points) == d._event.call_count == 32


@pytest.mark.parametrize("multi", [False, True])
def test_native_capacity_and_experiment_preflight(multi):
    d = object.__new__(RustDOSSession)
    d.native_extensions, d.deterministic, d.real_mode = True, True, False
    d._native_features = FEATURES if multi else {"run_data_range_v1"}
    d._viewer = None
    d.probe = SimpleNamespace(capabilities={"input": {}, "timing": {"guest_clock": True}})
    caps = d._capabilities()["instruction_breakpoints"]["native_range"]
    assert caps["max_ranges"] == (32 if multi else 1)
    points = [dict(key=f"access:{i}", params=dict(access="rw", view="native", max_steps=7,
                   address="1000:0200", cs=None, length=1)) for i in range(2)]
    doc = dict(controls=dict(breakpoints=points, hooks=[]), active_layers=[])
    if multi:
        assert d._access_experiment(doc)
    else:
        with pytest.raises(ValueError):
            d._access_experiment(doc)
    for key, value in (("access", "x"), ("max_steps", 8)):
        changed = deepcopy(doc)
        changed["controls"]["breakpoints"][1]["params"][key] = value
        with pytest.raises(ValueError):
            d._access_experiment(changed)


# INC via ADD WORD [0200],1 twice at the same IP. A later load at 0202
# touches only the first range. The high byte at 0201 never changes.
CODE = bytes.fromhex("b90200 8306000201 e2f9 a10202 ebfe")
IMAGE = CODE.ljust(256, bytes(1)) + bytes.fromhex("11223344")
SPECS = (("0202", 2, "r"), ("0201", 1, "w"), ("0200", 1, "r"), ("0200", 2, "rw"))


def _points(session, lane):
    result = []
    for i, (offset, width, mode) in enumerate(SPECS):
        options = {"view": "instruction"} if lane == "stock" else {}
        if lane != "dosbox" and not i:
            options["max_steps"] = 8
        point = session.breakpoint("1000:" + offset, length=width, access=mode, **options)
        if lane != "dosbox":
            assert point["max_steps"] == 8
            assert point["view"] == ("native" if lane == "native" else "instruction")
            result.append(point["breakpoint_id"])
    return result


def _collect(session, lane, keys):
    rows = []
    for index, (ip, data) in enumerate([(0x108, "12223344"), (0x108, "13223344"), (0x10d, "13223344")]):
        result = session.run(timeout_ms=10000)
        assert result["outcome"] == "breakpoint"
        regs = session.registers()
        row = (int(regs["instruction_pointer"], 16), session.memory("1000:0200", length=4)["hex"])
        assert row == (ip, data)
        rows.append(row)
        if lane == "dosbox":
            continue
        stop = result["stop_reason"]
        expected = keys[1:] if index < 2 else keys[:1]
        assert stop["breakpoint_ids"] == expected and result["breakpoint_id"] == expected[0]
        if lane == "native":
            assert result["access_view"] == "native"
            watch = result["native_data_watch"]
            assert watch["verified"] and watch == result["status"]["stop"]["data_watch"]
            assert [m["index"] for m in watch["matches"]] == ([1, 2, 3] if index < 2 else [0])
            assert watch["hit"] == watch["matches"][0]["hit"]
            assert all(a["native_data_op"] == watch["op"] for a in stop["data_accesses"])
            if index < 2:
                assert [a["access"] for a in stop["data_accesses"]] == ["w", "r"]
                assert stop["matched_operand_indices"] == {keys[1]: [0], keys[2]: [1], keys[3]: [1]}
                assert all(m["hit"]["cs_ip"].endswith(":0103") for m in watch["matches"])
                assert all((m["hit"]["reads"], m["hit"]["writes"]) == (1, 1) for m in watch["matches"])
            else:
                assert stop["matched_operand_indices"] == {keys[0]: [0]}
    assert session.memory("1000:0100", length=len(CODE))["hex"] == CODE.hex()
    return rows


@pytest.mark.skipif(not REFERENCE, reason="requires FDISBULL_DOSBOX")
@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize("real_mode", [False, True])
def test_paired_ordered_rmw_repeated_ip_and_restored_experiment(tmp_path, native, real_mode):
    exe = NATIVE if native else STOCK
    if not exe:
        pytest.skip("requires FDISBULL_NATIVE_RUST_DOS_BIN" if native else "requires RUST_DOS_BIN")
    lane = "native" if native else "stock"
    with machine(tmp_path, IMAGE.hex()) as p:
        with p.debugger(REFERENCE, tmp_path / "game", backend="dosbox") as ref:
            baseline = _collect(ref, "dosbox", _points(ref, "dosbox"))
        with p.debugger(exe, tmp_path / "game", backend="rust-dos", real_mode=real_mode,
                        native_extensions=native, deterministic=True) as d:
            keys = _points(d, lane)
            if native:
                initial = d.status()
                for opts in [dict(access="x", view="native"), dict(access="r", view="instruction"),
                             dict(access="rw", max_steps=9), dict(access="x")]:
                    with pytest.raises(ValueError):
                        d.breakpoint("1000:0103", **opts)
                assert d.status()["state_seq"] == initial["state_seq"]
            plan = dict(format="fdisbull-script-1", backend="rust-dos",
                        steps=[dict(op="run", expect="breakpoint", timeout_ms=10000)])
            saved = d.save_experiment("ordered ranges", script=plan)
            assert _collect(d, lane, keys) == baseline
            restored = d.restore_experiment(saved["artifact"])
            controls = restored["controls"]["breakpoints"]
            fresh = [controls[key]["breakpoint_id"] for key in keys]
            assert not set(keys).intersection(fresh)
            assert [p["key"] for p in d.controls()["breakpoints"]] == fresh
            assert _collect(d, lane, fresh) == baseline
    assert (tmp_path / "game/LOOP.COM").read_bytes() == IMAGE


def test_rep_orders_are_local_to_the_range(case):
    # Two MOVSB iterations, source 0200 and destination 0202. The first
    # store is order 0 in the destination span and 1 in the combined span.
    d = case.d
    d._native_feature = FEATURES.__contains__
    d.memory.return_value = {"hex": "11"}
    case.before.update(ram_bytes="f3a4", execution_bytes="f3a4")
    case.after["cs_ip"] = case.stop["cs_ip"] = case.reply["cs_ip"] = "1000:0102"
    for regs in (case.raw, case.stop["registers"]):
        regs.update(ip="0102", eip="00000102")
    case.point.update(linear=0x10202, length=2)
    other = dict(linear=0x10200, length=4, access="w")
    d._access_points["other"] = dict(case.point, **other, breakpoint_id="access:other")
    store = dict(access="w", linear=0x10202, physical=0x10202, width=1, order=0,
                 before="11", after="11", changed=False, value=0x11)
    read = dict(store, access="r", linear=0x10200, physical=0x10200)
    case.hit.update(bytes="f3a4", reads=0, writes=2, first_read=None, first_write=store, transfer=store)
    second_store = dict(store, order=1)
    second = dict(case.hit, reads=2, first_read=read, first_write=second_store, transfer=second_store)
    case.watch.update(linear=0x10202, length=2, also=[other],
                      matches=[dict(index=0, hit=case.hit), dict(index=1, hit=second)])
    stop = case.run()["stop_reason"]
    assert [a["native_data_access"]["order"] for a in stop["data_accesses"]] == [0, 1]
    assert stop["matched_operand_indices"] == {"access:range": [0], "access:other": [1]}
