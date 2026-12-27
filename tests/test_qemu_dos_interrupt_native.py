"""Standalone VGA BIOS step-over on a DOS guest with no reference executable."""
import os

import pytest

from support.dos_process_fixture import BASELINE_CONFIG, digest, prepare_dos_baseline
from test_paired_public_call_native import _video_case
from test_qemu_dos_workloads_native import _workload_inputs


@pytest.fixture
def video_runtime(tmp_path, request):
    if os.environ.get("FDISBULL_REQUIRE_QEMU_DOS_INTERRUPTS") != "1":
        pytest.skip("Select the independent DOS interrupt checks")
    assert os.environ.get("FDISBULL_REQUIRE_QEMU_DOS_OS") == "1"
    assert request.config.option.maxfail == 1 and not getattr(request.config.option, "numprocesses", None)
    runtime = _workload_inputs(paired=False)
    assert "dosbox" not in runtime
    runtime["boot"] = prepare_dos_baseline(
        runtime["boot_image"], tmp_path / "dos-baseline.img", runtime["mcopy"],
        config=b"SWITCHES=/F\r\n" + BASELINE_CONFIG)
    assert digest(runtime["boot_image"]) == runtime["boot_sha256"]
    return runtime


@pytest.mark.parametrize("route", ["operator", "client", "mz"])
def test_video_interrupt_returns_or_preserves_first_stop(tmp_path, video_runtime, route, record_property):
    result = _video_case(tmp_path / "qemu", video_runtime, True, route)
    assert result == (37 if route == "operator" else 0x13)
    record_property("route", route)
    record_property("boot_sha256", video_runtime["boot_sha256"])
    record_property("emulator_sha256", digest(video_runtime["qemu"]))
