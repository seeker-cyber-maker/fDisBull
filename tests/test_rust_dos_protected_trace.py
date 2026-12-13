"""Protected-mode fetches paired with stopped CS, CR0 and paging evidence."""
import json
import os

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_probe import RustDOSProbeError
from fdisbull.rust_dos_trace import RustDOSTraceMixin, _protected_snapshot
from test_rust_dos_trace import read_trace
from test_rust_dos_transfer import PROTECTED_LOOP, _paged_probe


native = pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")


def _check_protected(event, bits, paged):
    assert event["cpu_mode"] == "protected" and event["code_bits"] == bits
    assert event["projection"] == "protected-unmapped"
    assert event["project_address"] is event["project_segmented_address"] is None
    assert event["identity"]["context"] is event["identity"]["project_address"] is None
    assert not event["static_bytes_verified"] and "expected_runtime_bytes" not in event
    assert event["address"] == event["identity"]["runtime_address"] == dict(
        space="segmented", segment=event["cs"], offset=event["eip"])
    assert event["observation"]["registers_stage"] == "before-instruction"
    assert event["observation"]["instruction_completed"] is None
    assert "real_boundary" not in event and "branch" not in event
    context = event["address_context"]
    assert context["code_bits"] == bits and context["cpu_mode"] == "protected"
    assert context["paging_enabled"] is paged and context["cr0"] & 1
    assert bool(context["cr0"] & 0x80000000) is paged
    assert context["cs"]["selector"] == int(event["cs"], 16)
    assert bool(context["cs"]["attr"] & 0x4000) == (bits == 32)
    assert event["protected_boundary"]["icount"] == event["icount"]


@native
def test_trace_crosses_pe_then_far_jump_without_dos_projection(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    path = game / "PM.COM"
    path.write_bytes(PROTECTED_LOOP)
    database = tmp_path / "trace.fdb"
    with Project.create(database, path, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos",
                              deterministic=True, real_mode=True) as d:
            cs = int(d.registers()["cs"], 16)
            mixed = d.trace(count=16, timeout_ms=15000)["artifact"]
            protected = d.trace(count=4, timeout_ms=10000)["artifact"]
            assert d.status()["cpu_mode"] == "protected" and not d.status()["trace"]["enabled"]
    with Project(database) as project:
        doc = read_trace(project, mixed)
        assert doc["complete"] and doc["native_trace"]["collection"] == "single-step-pages"
        assert doc["projection_counts"] == {"verified": 12, "protected-unmapped": 4}
        events = doc["events"]
        assert all(e["cpu_mode"] == "real" and e["static_bytes_verified"] for e in events[:12])
        # The first protected fetch still uses the old paragraph-shaped cache.
        # The later flat code selector has no DOS source mapping either.
        jump = events[12]
        _check_protected(jump, 16, False)
        assert jump["execution_bytes"] == "66ff2e5001" and jump["address_context"]["cs"]["base"] == cs * 16
        assert [e["execution_bytes"] for e in events[13:]] == ["40", "ebfd", "40"]
        for event in events[13:]:
            _check_protected(event, 32, False)
        assert int(events[13]["eip"], 16) == cs * 16 + 0x140
        pc = dict(kind="pc-range", space="segmented", segment=8, start=cs * 16 + 0x140, end=cs * 16 + 0x141)
        result = project.event_trace_query(mixed, predicate=pc)
        assert result["matched_count"] == 2
        for row in result["rows"]:
            assert row["pc"] == dict(segment=8, offset=pc["start"], project=None, linear=None)
            assert row["site"] is None and row["mnemonic"] == "inc" and row["code_bits"] == 32
            assert row["execution_context"]["address_context"] == events[13]["address_context"]
        assert project.event_search_start(protected)["results"]["candidate_count"] == 0
        project_query = dict(kind="pc-range", space="project", start=0x10100, end=0x10200)
        result = project.event_trace_query(protected, predicate=project_query)
        assert result["unknown_count"] == 4 and not result["rows"]
        for key, bad in (("cpu_mode", "real"), ("code_bits", 16), ("address_context", {}),
                         ("execution_bytes", "90"), ("project_segmented_address", "1000:0140"),
                         ("protected_boundary", None)):
            forged = read_trace(project, protected)
            forged["events"][0][key] = bad
            with project.transaction(True):
                artifact = project._debug_artifact(doc["run"], "forged.json", "trace",
                                                   json.dumps(forged).encode(), {})["artifact"]
            with pytest.raises(ValueError, match="projection differs"):
                project.event_trace_query(artifact, predicate=pc)


@native
@pytest.mark.skipif(not (os.environ.get("FDISBULL_AS") and os.environ.get("FDISBULL_LD")),
                    reason="optional authored fixture needs explicit GNU x86 tools")
def test_paged_protected_fetches_and_address_context(tmp_path):
    from test_protected_mode_native import assemble_fixture

    game = tmp_path / "game"
    game.mkdir()
    path = assemble_fixture(game)
    database = tmp_path / "paged.fdb"
    with Project.create(database, path, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos",
                              deterministic=True, real_mode=True) as d:
            d.run(guest_ms=150, timeout_ms=10000)
            start = d.probe.registers()
            assert start["system"]["mode"] == "protected"
            trace = d.trace(count=6, timeout_ms=10000)["artifact"]
    with Project(database) as project:
        doc = read_trace(project, trace)
        assert doc["complete"] and doc["projection_counts"] == {"protected-unmapped": 6}
        assert {e["execution_bytes"] for e in doc["events"]} == {"74f7", "80bb0106000000"}
        for event in doc["events"]:
            _check_protected(event, 32, True)
            assert event["address_context"]["cr3"] == int(start["system"]["cr3"], 16)
        result = project.event_trace_query(trace, predicate=dict(kind="mnemonic", equals="cmp"))
        assert result["matched_count"] == 3
        for row in result["rows"]:
            assert row["site"] is row["pc"]["linear"] is row["pc"]["project"] is None
            assert row["registers"]["cr3"] == int(start["system"]["cr3"], 16)
            assert row["execution_context"]["address_context"]["paging_enabled"]


def _high_pc():
    probe = _paged_probe("protected")
    boundary = _protected_snapshot(probe.initial, probe.raw)
    fetch = dict(probe.raw, icount=boundary["icount"], code32=True,
                 protected_boundary=boundary, bytes="B8 34 12 00 00")
    fetch.pop("system")
    adapter = RustDOSTraceMixin()
    adapter.version = dict(id=1)
    return adapter, fetch


def test_protected_high_eip_is_not_truncated_or_guessed():
    adapter, fetch = _high_pc()
    fetch["projection"] = adapter._project_trace_entry(fetch, None)
    _check_protected(fetch, 32, True)
    assert fetch["address"]["offset"] == "12340100"
    fetch.pop("protected_boundary")
    fetch = {k: fetch[k] for k in ("cs", "eip", "ip", "eflags", "code32", "bytes")}
    assert adapter._project_trace_entry(fetch, None) == "unqualified-mode-or-pc"
    assert "cpu_mode" not in fetch and fetch["identity"]["runtime_address"] is None


@pytest.mark.parametrize("field,bad", [
    ("mode", "real"), ("code32", False), ("cr0", "80000010"), ("cr3", "wrong"),
    ("cpl", 4), ("state_seq", False), ("icount", -1), ("cs_ip", "0008:0100"),
    ("registers", {}), ("cs", {}),
])
def test_reject_contradictory_protected_boundary(field, bad):
    adapter, fetch = _high_pc()
    fetch["protected_boundary"][field] = bad
    with pytest.raises(RustDOSProbeError, match="projection differs"):
        adapter._project_trace_entry(fetch, None)


@pytest.mark.parametrize("field,bad", [
    ("ip", "0000"), ("eip", "00000100"), ("eax", "DEADBEEF"), ("code32", False),
    ("cs", "1000"), ("eflags", "00020202"), ("bytes", "90 90"), ("bytes", "0F"),
    ("real_boundary", {}), ("icount", 99999),
])
def test_reject_unpaired_protected_fetch(field, bad):
    adapter, fetch = _high_pc()
    fetch[field] = bad
    with pytest.raises(RustDOSProbeError, match="projection differs"):
        adapter._project_trace_entry(fetch, None)


@pytest.mark.parametrize("field,bad", [("state_seq", 55), ("stop_seq", 900), ("ip", "00FF"),
                                        ("eflags", "00020202"), ("cr0", "00000010")])
def test_reject_stale_stop_before_trace_arm(field, bad):
    probe = _paged_probe("protected")
    probe.raw[field] = bad
    with pytest.raises(RustDOSProbeError, match="Unverified protected-mode"):
        _protected_snapshot(probe.initial, probe.raw)


@native
def test_foreign_recorder_stale_stop_and_mismatched_fetch(tmp_path, monkeypatch):
    game = tmp_path / "game"
    game.mkdir()
    path = game / "PM.COM"
    path.write_bytes(PROTECTED_LOOP)
    with Project.create(tmp_path / "trace.fdb", path, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos",
                              deterministic=True, real_mode=True) as d:
            d.step(13)
            before = d.status()
            assert before["cpu_mode"] == "protected"
            d.probe.trace_start(count=5)
            try:
                with pytest.raises(RustDOSProbeError, match="Existing native trace"):
                    d.trace(count=2)
                assert d.status()["trace"]["remaining"] == 5
            finally:
                d.probe.trace_stop()
            with monkeypatch.context() as patch:
                read = d.probe.registers
                patch.setattr(d.probe, "registers", lambda: dict(read(), stop_seq=before["stop_seq"] + 1))
                with pytest.raises(RustDOSProbeError, match="Unverified protected-mode"):
                    d.trace(count=2)
                assert d.status()["icount"] == before["icount"]
            query = d.probe.trace_query

            def stale(**kwargs):
                page = query(**kwargs)
                page["entries"][0]["icount"] += 1
                return page

            monkeypatch.setattr(d.probe, "trace_query", stale)
            with pytest.raises(RustDOSProbeError, match="differs from the paused boundary"):
                d.trace(count=2)
            after = d.status()
            assert after["paused"] and not after["trace"]["enabled"]
            assert after["icount"] == before["icount"] + 1
            assert not [a for a in project.debug_artifacts()["artifacts"] if a["kind"] == "trace"]
