"""A layered timeline separates simulated instructions from actual CPU fetches."""

import json
import os

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from test_rust_dos_layers import machine, start


pytestmark = pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
# NOP, MOV AX,1234h, NOP, INC AX, MOV [0180],AX, DEC AX, INC BX
CODE = bytes.fromhex("90 b83412 90 40 a38001 48 43 ebfe").ljust(132, b"\0")


def _layer(p):
    # Read the original MOV opcode and its immediate byte as AX. Replace
    # the word store with a different destination. Both are execute-only.
    return p.debug_layer("read and redirect", kind="execute", patches=[
        dict(address="1000:0101", expected_hex="b83412", data_hex="a10101"),
        dict(address="1000:0106", expected_hex="a38001", data_hex="a38201")])["layer"]


def _document(p, artifact, path):
    p.debug_export(artifact, path)
    return json.loads(path.read_bytes())


@pytest.mark.parametrize("real_mode", [False, True])
def test_layer_stream_retains_independent_native_runs_after_restart(tmp_path, real_mode):
    with machine(tmp_path, CODE.hex()) as p:
        layer = _layer(p)
        with p.debugger(os.environ["RUST_DOS_BIN"], tmp_path / "game", backend="rust-dos",
                        real_mode=real_mode, deterministic=True) as d:
            d.layers([layer])
            with pytest.raises(ValueError):
                d.trace(count=7)
            result = d.trace(count=7, view="layered", timeout_ms=20000)
            assert result["kind"] == "layer-trace"
            assert result["metadata"]["complete"] and result["metadata"]["event_count"] == 7
            assert result["metadata"]["native_steps"] == 5
            assert result["metadata"]["substitutions"] == 2
            assert not result["metadata"]["native_fetch_overlay"]
            assert d.registers()["ip"] == "010B"
            assert d.memory("1000:0180", length=4)["hex"] == "0000b934"
            assert d.memory("1000:0100", length=11)["hex"] == CODE[:11].hex()
    with Project(tmp_path / "test.fdb") as p:
        doc = _document(p, result["artifact"], tmp_path / "layers.json")
        assert doc["active_layers"] == [layer]
        rows = doc["events"]
        assert [r["project_address"] for r in rows] == [hex(0x10100 + i) for i in (0, 1, 4, 5, 6, 9, 10)]
        assert [r["native_fetch"] for r in rows] == [True, False, True, True, False, True, True]
        assert [r["icount"] - rows[0]["icount"] for r in rows] == [0, 1, 1, 2, 3, 3, 4]
        assert all(r["observation"]["instruction_completed"] is None for r in rows)
        assert rows[1]["ram_bytes"] == "b83412" and rows[1]["execution_bytes"] == "a10101"
        assert rows[1]["substitution"]["data_accesses"][0]["before_hex"] == "b834"
        assert rows[4]["substitution"]["guest_ram_bytes_written"] == 2
        assert rows[4]["substitution"]["patch_bytes_written"] == 0
        assert [r["count"] for r in doc["native_traces"]] == [1, 2, 2]
        assert [r["first_event"] for r in doc["native_traces"]] == [0, 2, 5]
        native = []
        for i, group in enumerate(doc["native_traces"]):
            trace = _document(p, group["artifact"], tmp_path / f"native-{i}.json")
            assert trace["complete"] and trace["projection_counts"] == {"verified": group["count"]}
            native += [e["project_address"] for e in trace["events"]]
            assert p.event_trace_query(group["artifact"], predicate=dict(
                kind="pc-range", space="project", start=0x10100, end=0x10110))["matched_count"] == group["count"]
        assert native == [r["project_address"] for r in rows if r["native_fetch"]]
        with pytest.raises(ValueError):
            p.event_trace_query(result["artifact"], predicate=dict(kind="mnemonic", equals="mov"))


def test_compare_layer_traces_identifies_the_first_changed_instruction(tmp_path):
    with machine(tmp_path, CODE.hex()) as p, start(p, tmp_path) as d:
        layer = _layer(p)
        saved = d.save_experiment("alternate", script={
            "format": "fdisbull-script-1", "backend": "rust-dos",
            "steps": [{"op": "trace", "count": 7, "view": "layered"}]})
        comparison = d.compare_experiment(saved["artifact"], layers=[layer], timeout_ms=30000)
        assert comparison["ok"] and comparison["baseline_restored"], comparison["error"]
        row, = comparison["comparison"]["traces"]
        assert row["semantics"] == "rust-dos-layered-transitions"
        first = row["first_observed_difference"]
        assert first["index"] == 1 and "native_fetch" in first["fields"]
        assert first["baseline"]["execution_bytes"] == "b83412"
        assert first["layer"]["execution_bytes"] == "a10101"
        assert d.layers()["active"] == [] and d.registers()["ip"] == "0100"
        assert d.memory("1000:0180", length=4)["hex"] == "00000000"


def test_unqualified_or_conflicting_layers_cannot_produce_a_native_trace(tmp_path):
    with machine(tmp_path, CODE.hex()) as p, start(p, tmp_path) as d:
        with pytest.raises(ValueError):
            d.trace(count=129, view="layered")
        point = d.breakpoint("1000:0101")
        with pytest.raises(ValueError):
            d.trace(count=1, view="layered")
        d.delete_breakpoint(point)
        d.write_memory("1000:0100", "40", expected_hex="90")
        with pytest.raises(UnqualifiedBoundary):
            d.trace(count=1, view="layered")
        assert d.registers()["ip"] == "0100"
        assert not [x for x in p.debug_artifacts()["artifacts"] if "trace" in x["kind"]]


def test_all_substitutions_and_zero_native_intervals(tmp_path):
    with machine(tmp_path, CODE.hex()) as p, start(p, tmp_path) as d:
        d.layer_patch("adjust", "1000:0100", kind="execute", expected_hex="90b83412", data_hex="40bb0100")
        before = d.status()
        result = d.trace(count=2, view="layered")
        assert result["metadata"]["complete"]
        assert result["metadata"]["substitutions"] == 2 and result["metadata"]["native_traces"] == []
        assert before["icount"] == d.status()["icount"] and d.registers()["bx"] == "0001"
        assert not [x for x in p.debug_artifacts()["artifacts"] if x["kind"] == "trace"]


def test_layer_trace_publication_rolls_back_its_own_intervals_on_failure(tmp_path, monkeypatch):
    with machine(tmp_path, CODE.hex()) as p, start(p, tmp_path) as d:
        d.layers([_layer(p)])
        publish = d._artifact
        attempts = []

        def interrupted(name, kind, *args):
            attempts.append(kind)
            if kind == "layer-trace":
                raise RuntimeError("index write interrupted")
            return publish(name, kind, *args)

        monkeypatch.setattr(d, "_artifact", interrupted)
        with pytest.raises(RuntimeError, match="index write interrupted"):
            d.trace(count=5, view="layered")
        assert attempts == ["trace", "trace", "layer-trace"]
        assert not [x for x in p.debug_artifacts()["artifacts"] if "trace" in x["kind"]]
        # The database transaction never claims to rewind a guest.
        assert d.registers()["ip"] == "0109" and d.memory("1000:0182", length=2)["hex"] == "b934"


def test_invalid_script_layer_trace_rejects_before_first_transition(tmp_path):
    with machine(tmp_path, CODE.hex()) as p, start(p, tmp_path) as d:
        for options in (dict(view="layered", count=129), dict(view="not-a-view", count=1)):
            with pytest.raises(ValueError):
                d.script({"format": "fdisbull-script-1", "backend": "rust-dos",
                          "steps": [{"op": "step"}, {"op": "trace", **options}]})
            assert d.registers()["ip"] == "0100"


def test_layer_trace_ends_at_dos_handler_before_the_process_exit(tmp_path):
    with machine(tmp_path, "90 b8254c cd21") as p, start(p, tmp_path) as d:
        trace = d.trace(count=4, view="layered")
        assert not trace["metadata"]["complete"]
        assert trace["metadata"]["interrupted"] == "unqualified_boundary"
        assert trace["metadata"]["event_count"] == trace["metadata"]["native_steps"] == 3
        assert d.status()["stop"]["reason"] == "step"
        assert d.registers()["project_address"] is None
        doc = _document(p, trace["artifact"], tmp_path / "handler.json")
        assert doc["events"][-1]["execution_bytes"] == "cd21"
        assert doc["events"][-1]["observation"]["instruction_completed"] is None
        assert d.run(guest_ms=100)["stop"]["guest_exit"]["code"] == 37


@pytest.mark.skipif(not os.environ.get("FDISBULL_DOSBOX"), reason="requires FDISBULL_DOSBOX")
@pytest.mark.parametrize("real_mode", [False, True])
def test_layered_transition_bytes_and_endpoint_match_dosbox(tmp_path, real_mode):
    with machine(tmp_path, CODE.hex()) as p:
        layer = _layer(p)
        results = []
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            executable = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with p.debugger(executable, tmp_path / "game", backend=backend, deterministic=rust,
                            real_mode=rust and real_mode) as d:
                d.layers([layer])
                # The final reference row is pending at its fetch budget.
                trace = d.trace(count=7, view="layered") if rust else d.trace(count=8)
                record = _document(p, trace["artifact"], tmp_path / f"{backend}.json")
                rows = record["events"]
                if not rust:
                    pending = rows.pop()
                    assert pending["observation"]["instruction_completed"] is False
                    assert pending["project_address"] == "0x1010b"
                assert len(rows) == 7
                observed = []
                for row, size in zip(rows, [1, 3, 1, 1, 3, 1, 1], strict=True):
                    observed.append((row["project_address"], row["execution_bytes"][:2 * size],
                                     row["ram_bytes"][:2 * size]))
                registers = d.registers()
                results.append((observed, int(registers["instruction_pointer"], 16),
                                int(registers["general"]["eax"], 16) & 0xffff,
                                d.memory("1000:0180", length=4)["hex"]))
        assert results[0] == results[1]
        assert results[0][1:] == (0x10b, 0x34b8, "0000b934")
