"""A saved program steps through BIOS video and mouse services before drawing."""
from hashlib import sha256
import json
import os

import pytest

from fdisbull.project import Project


PROGRAM = bytes.fromhex(
    "66bc00020000 b81300 cd10 "  # 0109 set video mode 13h
    "b40f cd10 a28001 "          # 010d get mode and then save AL at 0180
    "b80300 cd33 "               # 0115 get buttons and coordinates
    "891e8201 890e8401 89168601 "
    "b800a0 8ec0 26c60610100c "  # slot 12 at A000:1010 (272, 12)
    "ebfe"
).ljust(0x80, b"\0") + bytes.fromhex("ff77 feff ffff ffff") + bytes(0x78)


def _route():
    steps = []

    def advance(count):
        steps.append(dict(op="step", mode="into", count=count, expect="step"))

    def service(site):
        for ip in (site, site + 2):
            if ip != site:
                steps.append(dict(op="step", mode="over", expect="step", timeout_ms=10000))
            steps.extend([
                {"op": "registers", "as": "cpu"},
                {"op": "assert", "value": "$cpu.project_address", "equals": hex(0x10000 + ip)},
                {"op": "assert", "value": "$cpu.general.esp", "equals": "0x00000200"},
            ])

    advance(2)
    service(0x109)
    advance(1)
    service(0x10d)
    advance(2)
    service(0x115)
    steps.extend([
        {"op": "memory", "address": "1000:0180", "length": 8, "as": "pending"},
        {"op": "assert", "value": "$pending.hex", "equals": "1377feffffffffff"},
    ])
    advance(3)
    steps.extend([
        {"op": "memory", "address": "1000:0180", "length": 4, "as": "buttons"},
        {"op": "assert", "value": "$buttons.hex", "equals": "13770000"},
        {"op": "memory", "address": "1000:0184", "length": 4},
    ])
    advance(3)
    steps.extend([
        {"op": "run", "guest_ms": 200, "timeout_ms": 5000},
        {"op": "frame-probe", "cell_grid": [320, 200], "points": [[272, 12]], "mode13h": True, "as": "pixel"},
        {"op": "assert", "value": "$pixel.samples.0.vram_byte", "equals": 12},
        {"op": "assert", "value": "$pixel.samples.0.rgb6", "equals": [63, 21, 21]},
    ])
    return dict(format="fdisbull-script-1", steps=steps)


def _readback(report, rust):
    assert report["ok"] and report["completed_steps"] == report["requested_steps"]
    rows = report["steps"]
    pairs = [row["result"] for row in rows if row["op"] == "step" and row["result"]["mode"] == "over"]
    assert len(pairs) == 3
    for step, ip, opcode in zip(pairs, (0x10b, 0x10f, 0x117), ("cd10", "cd10", "cd33"), strict=True):
        assert step["completed"] and step["outcome"] == "step" and step["steps"] == 1
        if rust:
            assert step["native_fetch"] and step["execution_bytes"] == opcode
            assert step["fallthrough_ip"] == ip and step["icount_delta"] > 0
        else:
            irq = step["interrupt"]
            assert irq["vector"] == int(opcode[2:], 16)
            if ip == 0x10f:
                assert irq["ax"] >> 8 == 0x0f
            else:
                assert irq["ax"] == (0x13 if ip == 0x10b else 3)
            assert step["return_point"]["released_by"] == "breakpoints.delete"
            assert int(step["return_point"]["address"]["offset"], 16) == ip
    # Compare each guest's stores to its own observed mouse registers.
    # Initial X and Y can differ across emulators.
    regs = [row["result"] for row in rows if row["op"] == "registers"][-1]["general"]
    pointer = [row["result"]["hex"] for row in rows if row["op"] == "memory"][-1]
    assert pointer == b"".join((int(regs[k], 16) & 0xffff).to_bytes(2, "little") for k in ("ecx", "edx")).hex()
    sample = next(row["result"]["samples"][0] for row in rows if row["op"] == "frame-probe")
    assert sample["vram_offset"] == 0x1010


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires native DOSBox-X and Rust-DOS")
def test_saved_bios_calls_and_vga_store(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "SERVICES.COM"
    binary.write_bytes(PROGRAM)
    database = tmp_path / "bios.fdb"
    with Project.create(database, binary, image="com") as p:
        p.analyze()
        saved = p.debug_save_script("bios.json", _route())
    for backend, real in [("rust-dos", False), ("rust-dos", True), ("dosbox", False)]:
        rust = backend == "rust-dos"
        exe = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
        with Project(database) as p, p.debugger(exe, game, backend=backend, deterministic=rust, real_mode=real) as d:
            report = d.script(script_id=saved["script_id"], timeout_ms=30000)
            assert report["ok"], report["error"]
            assert d.controls()["breakpoints"] == []
        with Project(database) as p:
            path = tmp_path / (report["artifact"] + ".json")
            p.debug_export(report["artifact"], path)
            route = tmp_path / (report["script_artifact"] + ".json")
            p.debug_export(report["script_artifact"], route)
            assert sha256(route.read_bytes()).hexdigest() == report["script_sha256"] == saved["sha256"]
            _readback(json.loads(path.read_bytes()), rust)
