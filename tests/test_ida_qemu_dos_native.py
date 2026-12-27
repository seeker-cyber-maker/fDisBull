"""Opt-in real IDA interface-31 session against the native QEMU DOS backend."""
import os
from pathlib import Path
import socket

import pytest

from fdisbull import ida_wire as w
from fdisbull.ida_dosbox import DOSRemoteDebugger, Endpoint
from fdisbull.project import Project

_COM = bytes.fromhex(
    "b401cd1674fab400cd16a24001c6064101a5"
    "b400cd1a89164201b400cd1a2b16420183fa0272f3b8254ccd21"
).ljust(0x42, b"\0")


def _runtime():
    if os.environ.get("FDISBULL_REQUIRE_IDA_QEMU_DOS") != "1":
        pytest.skip("Set FDISBULL_REQUIRE_IDA_QEMU_DOS=1 for the native IDA endpoint gate")
    names = ("FDISBULL_QEMU_DOS", "FDISBULL_QEMU_DOS_BOOT_IMAGE",
             "FDISBULL_QEMU_DOS_MCOPY", "FDISBULL_QEMU_DOS_FIRMWARE",
             "FDISBULL_QEMU_IMG")
    values = {name: os.environ.get(name) for name in names}
    missing = [name for name, value in values.items() if not value]
    if missing:
        pytest.fail("Missing native IDA endpoint inputs: " + ", ".join(missing))
    resolved = {name: str(Path(value).expanduser().resolve(strict=True))
                for name, value in values.items() if name != "FDISBULL_QEMU_DOS_MCOPY"}
    # Keep mtools' selected command name when mcopy is a multi-call symlink.
    resolved["FDISBULL_QEMU_DOS_MCOPY"] = str(
        Path(values["FDISBULL_QEMU_DOS_MCOPY"]).expanduser().absolute())
    return resolved


def test_native_qemu_dos_endpoint_serves_the_public_ida_session(tmp_path):
    runtime = _runtime()
    source = tmp_path / "CHECK.COM"
    source.write_bytes(_COM)
    database = tmp_path / "check.fdb"
    with Project.create(database, source, image="com") as project:
        project.analyze(max_instructions=64)
    with Endpoint(database, runtime["FDISBULL_QEMU_DOS"], tmp_path,
                  backend="qemu-dos",
                  dos_boot_image=runtime["FDISBULL_QEMU_DOS_BOOT_IMAGE"],
                  dos_mcopy=runtime["FDISBULL_QEMU_DOS_MCOPY"],
                  qemu_firmware=runtime["FDISBULL_QEMU_DOS_FIRMWARE"],
                  qemu_checkpoint_tool=runtime["FDISBULL_QEMU_IMG"],
                  boot_timeout_ms=120000) as endpoint:
        client = DOSRemoteDebugger(socket.create_connection(endpoint.address, timeout=5),
                                   password=Path(endpoint.password_file).read_text().strip())
        try:
            started = client.start(source.name, bits=16)
            module = started["module"]
            assert module["base"] > 0 and module["size"] == len(_COM)
            assert client.read(module["base"], 12) == _COM[:12]
            software = client.breakpoint(module["base"] + 2)
            stopped = client.run(15000)
            assert stopped["stop_reason"]["kind"] == "breakpoint", stopped
            assert client.registers()["eip"] == 0x102
            client.delete_breakpoint(software)
            stepped = client.step(5000)
            assert stepped["stop_reason"]["kind"] == "step", stepped
            client.set_register("eax", 0xabcdef01)
            assert client.registers()["eax"] == 0xabcdef01
            client.write(module["base"] + 0x40, b"\x29\0")
            assert client.read(module["base"] + 0x40, 2) == b"\x29\0"
            bounded = client.extension("run", timeout_ms=50)
            assert bounded["context"] == "machine"
            client.request(w.TERM).finish()
        finally:
            client.close()
    assert endpoint.error is None
    assert source.read_bytes() == _COM


def test_native_qemu_timeout_watchpoint_and_dos_exit_status(tmp_path):
    runtime = _runtime()
    # Wait on our release byte, write one watched byte, then return DOS code 37.
    source = tmp_path / "WATCH.COM"
    source.write_bytes(bytes.fromhex("803e20010074f9c6062101a5b8254ccd21").ljust(0x22,b"\0"))
    database = tmp_path / "watch.fdb"
    with Project.create(database, source, image="com"):
        pass
    with Endpoint(database, runtime["FDISBULL_QEMU_DOS"], tmp_path, backend="qemu-dos",
                  dos_boot_image=runtime["FDISBULL_QEMU_DOS_BOOT_IMAGE"],
                  dos_mcopy=runtime["FDISBULL_QEMU_DOS_MCOPY"],
                  qemu_firmware=runtime["FDISBULL_QEMU_DOS_FIRMWARE"],
                  qemu_checkpoint_tool=runtime["FDISBULL_QEMU_IMG"]) as endpoint:
        client = DOSRemoteDebugger(socket.create_connection(endpoint.address, timeout=5),
                                   password=Path(endpoint.password_file).read_text().strip())
        try:
            started = client.start(source.name, bits=16)
            base = started["module"]["base"]
            processes = client.request(w.PROCESSES)
            assert (processes.dd(), processes.dd(), processes.dd(), processes.string()) == (
                1, 1, started["pid"], source.name)
            processes.finish()
            assert client.run(500)["stop_reason"]["kind"] == "timeout"
            assert client.read(base + 0x20, 2) == b"\0\0"
            watched = client.breakpoint(base + 0x21, access="w")
            client.write(base + 0x20, b"\x01")
            stop = client.run(10000)["stop_reason"]
            assert stop["kind"] == "watchpoint" and stop["breakpoint_ids"] == [watched], stop
            client.delete_breakpoint(watched)
            exited = client.run(10000)
            assert exited["state"] == "exited" and exited["exit_code"] == 37, exited
            client.request(w.TERM).finish()
        finally:
            client.close()
    assert endpoint.error is None
