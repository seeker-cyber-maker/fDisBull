"""Only authored DOS fixtures may be used for debugger acceptance."""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from fdisbull.doctor import doctor


def test_rust_dos_doctor_refuses_qemu_options(tmp_path):
    result = doctor(backend="rust-dos", executable=sys.executable, kernel="unused", output=tmp_path / "out")
    assert result["status"] == "failed" and not result["native_state_restored"]
    assert "QEMU" in result["checks"][-1]["error"]
    assert result["artifacts"] == {}


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
def test_rust_dos_doctor_cli(tmp_path):
    target = tmp_path / "evidence"
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
    proc = subprocess.run([sys.executable, "-m", "fdisbull", "doctor", "--backend", "rust-dos",
                           "--executable", os.environ["RUST_DOS_BIN"], "--boot-timeout-ms", "45000",
                           "--output", str(target)], timeout=120, capture_output=True, text=True, env=env)
    assert proc.stdout, proc.stderr
    report = json.loads(proc.stdout)["result"]
    assert proc.returncode == 0 and report["status"] == "passed", report["checks"][-1]
    assert report["backend"] == "rust-dos" and report["native_state_restored"]
    assert report["capabilities"]["deterministic"] and report["limitations"]["not_exercised"]
    assert report["mouse_observation"]["guest_xy"] == [80, 40]
    assert all(check["status"] == "passed" for check in report["checks"])
    assert {item.name for item in target.iterdir()} == {"trace.json", "frame.png", "click.png", "receipt.json"}
    trace = json.loads((target / "trace.json").read_text())
    assert [e["project_address"] for e in trace["events"]] == ["0x10012", "0x10013"]
    assert trace["projection_counts"] == {"verified": 2}
    assert (target / "frame.png").read_bytes().startswith(b"\x89PNG")
    assert json.loads((target / "receipt.json").read_text())["status"] == "passed"
