"""Stay inside the checked-access contract through a long register-only loop."""
from contextlib import contextmanager
import os
import time

import pytest

from fdisbull.project import Project
from fdisbull.debug_script import validate_script
from fdisbull.rust_dos_blocks import try_register_block
from fdisbull.rust_dos_boundary import UnqualifiedBoundary


CODE = bytes.fromhex(
    "b9 00 02 "  # MOV CX,512
    "b8 00 00 "  # MOV AX,0
    "40 e2 fd "  # INC AX, LOOP 0106
    "a3 40 01 "  # 0109 writes the same value
    "8b 1e 40 01 "  # 010c reads it back
    "eb fe"
).ljust(64, b"\0") + bytes.fromhex("0002")


@contextmanager
def _session(root, mode, code=CODE):
    rust = mode != "dosbox"
    path = os.environ.get("RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX")
    if not path:
        pytest.skip("requires a live DOS debugger")
    game = root / mode
    game.mkdir()
    binary = game / "COUNT.COM"
    binary.write_bytes(code)
    with Project.create(root / (mode + ".fdb"), binary, image="com") as project:
        project.analyze()
        with project.debugger(path, game, backend="rust-dos" if rust else "dosbox",
                              real_mode=mode == "real", deterministic=rust) as session:
            yield session


def _reading(session):
    regs = session.registers()
    return (int(regs["instruction_pointer"], 16),
            *(int(regs["general"][name], 16) & 0xffff for name in ("eax", "ebx", "ecx")),
            session.memory("1000:0140", length=2)["hex"])


@pytest.mark.parametrize("mode", ["v86", "real"])
def test_data_stop_beyond_default_limit(tmp_path, mode):
    trials = []
    for backend in ["dosbox", mode]:
        rust = backend != "dosbox"
        with _session(tmp_path, backend) as d:
            options = dict(view="instruction", max_steps=2048) if rust else {}
            point = d.breakpoint("1000:0140", access="rw", length=2, **options)
            got = []
            for number in (1027, 1):
                stop = d.run(timeout_ms=12000)
                assert stop["outcome"] == "breakpoint"
                got.append(_reading(d))
                if rust:
                    assert stop["breakpoint_id"] == point["breakpoint_id"]
                    assert stop["steps"] == number and stop["max_steps"] == 2048
                    assert stop["stop_reason"]["data_access"]["changed"] is False
                    assert stop["batched_steps"] == number - 1
                    assert stop["native_batches"] < 20
            trials.append(got)
    assert trials[0] == trials[1]
    assert trials[0][-1] == (0x110, 512, 512, 0, "0002")


@pytest.mark.parametrize(("mode", "limit"), [("real", 10_000), ("v86", 9_999)])
def test_unchanged_write_at_search_ceiling(tmp_path, mode, limit):
    # Three setup instructions and 4,998 INC/LOOP pairs leave the store pending.
    code = bytes.fromhex(
        "b9 86 13 b8 00 00 bb 00 00 "  # CX = 4998, AX = BX = 0
        "40 e2 fd a3 40 01 8b 1e 40 01 eb fe"
    ).ljust(64, b"\0") + bytes.fromhex("8613")
    with _session(tmp_path, "dosbox", code) as ref:
        ref.breakpoint("1000:0140", access="rw", length=2)
        expected = []
        for _ in range(2):
            assert ref.run()["outcome"] == "breakpoint"
            expected.append(_reading(ref))
    assert expected == [(0x10f, 4998, 0, 0, "8613"), (0x113, 4998, 4998, 0, "8613")]
    with _session(tmp_path, mode, code) as d:
        point = d.breakpoint("1000:0140", access="rw", length=2, view="instruction", max_steps=limit)
        stop = d.run(timeout_ms=90_000)
        assert stop["batched_steps"] == 9_999
        if limit == 9_999:
            assert stop["outcome"] == "instruction_budget" and stop["steps"] == limit
            assert _reading(d) == (0x10c, 4998, 0, 0, "8613")
            stop = d.run()
        assert stop["steps"] == (1 if limit == 9_999 else 10_000)
        for index, kind in enumerate(("w", "r")):
            if index:
                stop = d.run()
                assert stop["steps"] == 1
            assert stop["outcome"] == "breakpoint" and stop["breakpoint_id"] == point["breakpoint_id"]
            access = stop["stop_reason"]["data_access"]
            assert access["access"] == kind and not access["changed"]
            assert access["native_fetch"] and not access["hardware_bus_observed"]
            assert _reading(d) == expected[index]


@pytest.mark.parametrize("mode", ["v86", "real"])
def test_intermediate_limits_and_execution_points(tmp_path, mode):
    with _session(tmp_path, mode) as d:
        d.breakpoint("1000:0140", access="rw", length=2, max_steps=400)
        point = d.breakpoint("1000:0109", view="instruction")
        assert point["max_steps"] == 400
        for count in (199, 399):
            result = d.run(timeout_ms=10000)
            assert result["steps"] == result["batched_steps"] == 400
            assert result["outcome"] == "instruction_budget" and not result["stop_reason"]
            assert _reading(d)[:2] == (0x106, count)
        stop = d.step(300)
        assert stop["completed"] is False and stop["steps"] == 226
        assert stop["stop_reason"]["execution_breakpoint_ids"] == [point["breakpoint_id"]]
        assert _reading(d)[:2] == (0x109, 512)
        assert d.step()["stop_reason"]["data_access"]["access"] == "w"


def test_register_target_inside_loop_stops_on_each_visit(tmp_path):
    with _session(tmp_path, "v86") as d:
        point = d.breakpoint("1000:0106", view="instruction", max_steps=5000)
        d.breakpoint("1000:0140", access="rw", length=2)
        for i in range(3):
            run = d.run()
            assert run["breakpoint_id"] == point["breakpoint_id"]
            assert run["steps"] == run["batched_steps"] == 2
            assert _reading(d)[:2] == (0x106, i)


@pytest.mark.parametrize("damage", [
    "missing", "bytes", "ip", "eax", "counter", "pc", "endpoint", "active", "total", "watch", "stop",
])
def test_inconsistent_batch_never_returns_a_clean_stop_or_retries(tmp_path, monkeypatch, damage):
    with _session(tmp_path, "v86") as d:
        d.breakpoint("1000:0140", access="rw", max_steps=2000)
        calls = []
        original = d.probe._json_request

        def intercept(method, path, *args, **kwargs):
            result = original(method, path, *args, **kwargs)
            if path == "/api/control/step":
                calls.append(args[0]["count"])
                if damage == "pc":
                    result["cs_ip"] = "0000:FFFF"
            elif path.startswith("/api/trace?") and calls:
                rows = result["entries"]
                if damage == "missing":
                    rows.pop()
                elif damage == "bytes":
                    rows[1]["bytes"] = "90"
                elif damage == "ip":
                    rows[1]["ip"] = "FFFF"
                elif damage == "eax":
                    rows[1]["eax"] = "BADDC0DE"
                elif damage == "counter":
                    rows[1]["icount"] += 1
            elif path == "/api/registers" and calls and damage == "endpoint":
                result["ip"] = "FFFF"
            elif path == "/api/status" and calls:
                if damage == "active":
                    result["trace"]["active"] = True
                elif damage == "total":
                    result["trace"]["total_recorded"] += 1
                elif damage == "watch":
                    result["watchpoints"] = 1
                elif damage == "stop":
                    result["stop"]["reason"] = "watchpoint"
            return result

        monkeypatch.setattr(d.probe, "_json_request", intercept)
        with pytest.raises(ValueError, match="(native|block|endpoint)"):
            d.step(32)
        assert d.closed and calls == [32]


def test_refusal_before_trace_arm_keeps_delta_recovery_available(tmp_path):
    with _session(tmp_path, "real") as d:
        d.cpu_delta_start([dict(address="1000:0140", length=2)], max_steps=4)
        d.cpu_delta_record(2)
        assert d.cpu_delta_rewind(1)["history"]["frozen"]
        before = _reading(d)
        d.breakpoint("1000:0140", access="rw", max_steps=500)
        with pytest.raises(ValueError, match="frozen"):
            d.run()
        assert not d.closed and _reading(d) == before
        d.cpu_delta_recover()
        assert not d.cpu_delta_status()["frozen"]


def test_stale_first_fetch_refused_before_dispatch_without_closing():
    class Changed:
        runtime_base = 0x10000
        module_size = 0x1000
        closed = False
        _access_points = {}

        def _expected_image(self):
            return b"\x90" * self.module_size

        def memory(self, address, length):
            return {"hex": "90" * length}

        def _close_after_error(self, exc):
            self.closed = True

    d = Changed()
    before = dict(registers=dict(cs=0x1000, eip=0x100, eax=0, eflags=0x202), execution_bytes="39c0")
    with pytest.raises(UnqualifiedBoundary, match="register block"):
        try_register_block(d, before, 4, time.monotonic()+1)
    assert not d.closed


@pytest.mark.parametrize("options", [
    {"max_steps": 0}, {"max_steps": True}, {"max_steps": 10001},
    {"max_string_bytes": 0}, {"max_string_bytes": 65536}, {"max_string_bytes": False},
    {"view": "rep-element", "max_steps": 4096}, {"view": "layered", "max_string_bytes": 1024},
    {"view": "static", "access": "w", "max_steps": 512},
])
def test_invalid_window_rejected_by_script_preflight(options):
    point = dict(op="breakpoint", address="1000:0140", access="rw", view="instruction")
    point.update(options)
    with pytest.raises(ValueError, match="instruction view"):
        validate_script(dict(format="fdisbull-script-1", backend="rust-dos",
                             steps=[dict(op="run", guest_ms=1), point]))


def test_explicit_budget_survives_control_restore_and_rejects_mixed_limits(tmp_path):
    with _session(tmp_path, "v86") as d:
        options = dict(max_steps=1029, max_string_bytes=4096)
        point = d.breakpoint("1000:0140", access="r", **options)
        nxt = d.breakpoint("1000:0110", view="instruction")
        for budget, value in options.items():
            assert nxt[budget] == value
            with pytest.raises(ValueError, match=budget):
                d.breakpoint("1000:0141", access="r", **{budget: value + 1})
        plan = dict(format="fdisbull-script-1", backend="rust-dos",
                    steps=[dict(op="run", expect="breakpoint", timeout_ms=12000)])
        saved = d.save_experiment("long loop", script=plan)
        d.delete_breakpoint(point)
        d.delete_breakpoint(nxt)
        restored = d.restore_experiment(saved["artifact"])
        bindings = restored["controls"]["breakpoints"]
        for item in bindings.values():
            assert all(item[key] == value for key, value in options.items())
        report = d.script(script=plan, timeout_ms=15000)
        assert report["ok"], report["error"]
        hit = report["steps"][0]["result"]
        assert hit["steps"] == 1028 and hit["batched_steps"] == 1026
        assert hit["stop_reason"]["breakpoint_ids"] == [
            bindings[old["breakpoint_id"]]["breakpoint_id"] for old in (point, nxt)]
        assert _reading(d) == (0x110, 512, 512, 0, "0002")


def test_unpredictable_flags_split_the_block_and_a_timed_run_does_not_batch(tmp_path):
    code = bytes.fromhex("90 90 31 c0 90 90 a3 40 01 eb fe").ljust(66, b"\0")
    with _session(tmp_path, "real", code) as d:
        d.breakpoint("1000:0140", access="rw", max_steps=400)
        hit = d.run()
        assert hit["steps"] == 6 and hit["native_batches"] == 2 and hit["batched_steps"] == 4
        assert hit["stop_reason"]["data_access"]["changed"] is False
    with _session(tmp_path, "v86", code) as d:
        d.breakpoint("1000:0140", access="rw", max_steps=400)
        hit = d.run(guest_ms=1000)
        assert hit["outcome"] == "breakpoint" and hit["steps"] == 6
        assert hit["native_batches"] == hit["batched_steps"] == 0
