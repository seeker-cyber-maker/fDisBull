"""Branch continuity at the boundary between native and substituted instructions."""
import json
import os

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from test_rust_dos_layers import machine, start


pytestmark = pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
CODE = "eb02 4040 9090 4343 41 ebfe"


def _branch(d):
    d.layer_patch("skip", "1000:0104", kind="execute", expected_hex="9090", data_hex="eb02")


@pytest.mark.parametrize("register", ["eip", "eax"])
def test_mixed_branch_rejects_inconsistent_native_endpoint(tmp_path, monkeypatch, register):
    with machine(tmp_path, CODE) as p, start(p, tmp_path) as d:
        _branch(d)
        request = d.probe._json_request

        def inconsistent(method, path, *args, **kwargs):
            reply = request(method, path, *args, **kwargs)
            if path == "/api/control/step":
                regs = reply["registers"]
                regs[register] = f"{int(regs[register], 16) ^ 1:08X}"
            return reply

        monkeypatch.setattr(d.probe, "_json_request", inconsistent)
        with pytest.raises(UnqualifiedBoundary, match="endpoint"):
            d.trace(count=3, view="layered")
        assert d.registers()["ip"] == "0104"
        assert not [a for a in p.debug_artifacts()["artifacts"] if "trace" in a["kind"]]


@pytest.mark.parametrize("real_mode", [False, True])
def test_native_branch_never_crosses_substitution_after_restart(tmp_path, real_mode):
    with machine(tmp_path, CODE) as p:
        with p.debugger(os.environ["RUST_DOS_BIN"], tmp_path / "game", backend="rust-dos",
                        real_mode=real_mode, deterministic=True) as d:
            _branch(d)
            trace = d.trace(count=5, view="layered")
    with Project(tmp_path / "test.fdb") as p:
        path = tmp_path / "branch.json"
        p.debug_export(trace["artifact"], path)
        doc = json.loads(path.read_bytes())
        assert doc["complete"] and doc["substitutions"] == 1 and doc["native_steps"] == 4
        assert [e["project_address"] for e in doc["events"]] == [
            "0x10100", "0x10104", "0x10108", "0x10109", "0x10109"]
        assert [e["native_fetch"] for e in doc["events"]] == [True, False, True, True, True]
        assert [g["count"] for g in doc["native_traces"]] == [1, 3]
        for group, expected in zip(doc["native_traces"], [["unknown"], ["target", "unknown"]], strict=True):
            rows = p.event_trace_query(group["artifact"], predicate=dict(kind="mnemonic", equals="jmp"))["rows"]
            assert [row["observation"]["branch"]["next_fetch"] for row in rows] == expected
