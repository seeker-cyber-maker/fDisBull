"""Public keyboard script receipts compared with an authored DOS BIOS consumer."""
import json

import pytest
from test_rust_dos_layers import machine
from rust_dos_script_cases import PROFILES, launch


pytestmark = pytest.mark.parametrize("lane", PROFILES)


# Poll BIOS Ctrl (INT 16h AH=02) until pressed, then until released. Keep
# separate observations at 0140 and 0141 and store three BIOS words at 0142.
PROGRAM = bytes.fromhex(
    "b402 cd16 2404 a24001 74f5 "
    "b402 cd16 2404 a24101 75f5 "
    "bf4201 fc " + "30e4 cd16 ab " * 3 + "ebfe"
).ljust(72, bytes(1))


def advance(ms):
    return dict(op="run", guest_ms=ms, timeout_ms=8000, expect="guest_time")


def sample():
    return dict(op="memory", address="1000:0140", length=8)


def test_keyboard_lease_transition_then_bios_words(tmp_path, lane):
    plan = {"format": "fdisbull-script-1", "steps": [
        {"op": "keyboard.state"}, sample(),
        {"op": "keyboard.key-down", "key": "ctrl", "as": "held"},
        advance(150), {"op": "keyboard.state"}, sample(),
        {"op": "keyboard.key-up", "lease": "$held.lease"},
        advance(150), {"op": "keyboard.state"}, sample(),
        {"op": "keyboard.press", "key": "o", "hold_ms": 30, "gap_ms": 20},
        advance(200), sample(),
        {"op": "keyboard.type", "text": "A!", "hold_ms": 30, "gap_ms": 20},
        advance(350), sample(), {"op": "keyboard.state"}, {"op": "registers"},
    ]}
    with machine(tmp_path, PROGRAM.hex()) as p, launch(p, tmp_path / "game", lane) as d:
        saved = p.debug_save_script("keys.json", plan)
        report = d.script(script_id=saved["script_id"], timeout_ms=45000)
        assert report["ok"], report["error"]
        assert report["script_sha256"] == saved["sha256"]
        assert report["completed_steps"] == len(plan["steps"]) and report["input_cleanup"] is None
        rows = report["steps"]
        states = [s["result"]["keyboard"] for s in rows if s["op"] == "keyboard.state"]
        assert [s["owned_keys"] for s in states] == [0, 1, 0, 0]
        assert [s["pending_events"] for s in states] == [0, 0, 0, 0]
        down, up, press, typed = [s["result"] for s in rows if s["op"] in (
            "keyboard.key-down", "keyboard.key-up", "keyboard.press", "keyboard.type")]
        assert down["lease"] == up["lease"] and up["consumed"] is True
        assert down["key"] == up["key"] == "ctrl"
        if lane != "dosbox":
            assert states[1]["owned_leases"] == [down["lease"]]
            assert states[2]["owned_leases"] == states[3]["owned_leases"] == []
            receipts = (down, up, press, typed)
            assert len({r["op"] for r in receipts}) == 4
            for result in receipts:
                assert result["held"] and not result["delivered"]
                assert d.input_result(result["op"])["delivered"] is True
        # Ctrl-O would yield 0F18. Plain 'o' proves the released modifier
        # did not leak into the next stroke. A! requires shifted BIOS keys.
        memories = [s["result"]["hex"] for s in rows if s["op"] == "memory"]
        assert memories == ["0000000000000000", "0404000000000000", "0400000000000000",
                            "04006f1800000000", "04006f18411e2102"]
        regs = rows[-1]["result"]
        assert int(regs["instruction_pointer"], 16) == 0x129
        assert int(regs["general"]["edi"], 16) & 0xffff == 0x148
        assert d.memory("1000:0140", length=8)["hex"] == memories[-1]
        assert d.memory("1000:0100", length=0x40)["hex"] == PROGRAM[:0x40].hex()
    assert (tmp_path / "game/LOOP.COM").read_bytes() == PROGRAM


def test_failed_keyboard_script_closes_owner_and_retains_report(tmp_path, lane):
    with machine(tmp_path, PROGRAM.hex()) as p, launch(p, tmp_path / "game", lane) as d:
        report = d.script(script={"format": "fdisbull-script-1", "steps": [
            {"op": "keyboard.key-down", "key": "ctrl", "as": "held"},
            advance(150), sample(),
            {"op": "assert", "value": "$held.key", "equals": "shift"},
            {"op": "keyboard.key-up", "lease": "$held.lease"},
        ]}, timeout_ms=15000)
        assert not report["ok"] and report["completed_steps"] == 3
        assert report["error"]["index"] == 3 and report["error"]["op"] == "assert"
        assert report["steps"][2]["result"]["hex"] == "0404000000000000"
        assert [r["op"] for r in report["steps"]] == ["keyboard.key-down", "run", "memory", "assert"]
        assert report["input_cleanup"]["closed"] is True and d.closed
        path = tmp_path / "failed.json"
        p.debug_export(report["artifact"], path)
        recorded = json.loads(path.read_bytes())
        assert recorded["input_cleanup"] == report["input_cleanup"] and recorded["error"] == report["error"]
    assert (tmp_path / "game/LOOP.COM").read_bytes() == PROGRAM
