"""Scripted DOS code overlays, checkpoint replay and explicit backend edit boundaries."""
import hashlib
import json

import pytest

from native_fixture import WAIT_FOR_DOS_VIDEO
from test_rust_dos_layers import machine
from rust_dos_script_cases import PROFILES, launch, script


pytestmark = pytest.mark.parametrize("lane", PROFILES)


def exported(project, root, item):
    dest = root / (item["artifact"] + ".json")
    project.debug_export(item["artifact"], dest)
    raw = dest.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == item["sha256"]
    return json.loads(raw)


def test_script_layers_branch_cave_and_hooks(tmp_path, lane):
    # XOR AX,AX sets ZF. Inverting JNZ skips a RAM-patched MOV, so INC leaves AX=1.
    image = bytes.fromhex("31c0 7503 b83412 40 ebfe").ljust(80, bytes(1))
    with machine(tmp_path, image.hex()) as p, launch(p, tmp_path / "game", lane) as d:
        patch, enabled, branch, cave, stack, code, ram, body, capture = script(d,
            {"op": "layer-patch", "name": "literal", "address": "1000:0105", "kind": "ram",
             "expected_hex": "3412", "data_hex": "7856", "activate": False, "as": "literal"},
            {"op": "layer-enable", "layer": "$literal.layer"},
            {"op": "branch", "name": "invert JNZ", "address": "1000:0102", "mode": "invert", "as": "branch"},
            {"op": "cave", "name": "return", "address": "1000:0120", "code_hex": "b8efbe",
             "return_to": "1000:0108", "as": "cave"},
            {"op": "layer-stack", "active": ["$literal.layer", "$branch.layer", "$cave.layer"]},
            {"op": "code", "address": "1000:0100", "length": 10},
            {"op": "code", "address": "1000:0100", "length": 10, "view": "ram"},
            {"op": "code", "address": "1000:0120", "length": 8},
            {"op": "capture-code", "address": "1000:0100", "length": 10})
        layers = [item["layer"] for item in (patch, branch, cave)]
        assert enabled["active"] == layers[:1] and stack["active"] == layers
        assert stack["ram_bytes"] == 2 and stack["guest_instructions_during_transition"] == 0
        assert code["hex"] == "31c07403b8785640ebfe" and ram["hex"] == "31c07503b8785640ebfe"
        assert body["hex"] == "b8efbe" + cave["far_jump_hex"]
        jump = bytes.fromhex(cave["far_jump_hex"])
        assert jump[0] == 0xea and int.from_bytes(jump[3:], "little") * 16 + int.from_bytes(jump[1:3], "little") == int(cave["return_runtime_linear"], 16)
        assert d.memory("1000:0120", length=8)["hex"] == "00"*8
        doc = exported(p, tmp_path, capture)
        assert doc["execution_proven"] is False and doc["active_layers"] == layers
        assert doc["hex"] == code["hex"] and doc["identity"]["source_sha256"] == hashlib.sha256(image).hexdigest()
        assert doc["instructions"][1]["bytes"] == "7403"
        # Arm a real redirect on the reached INC, then remove it before proceeding.
        hook, active, deleted, empty = script(d,
            {"op": "hook", "address": "1000:0107", "actions": [{"op": "redirect", "address": "1000:0120"}], "as": "h"},
            {"op": "hooks"}, {"op": "delete-hook", "hook": "$h.hook"}, {"op": "hooks"})
        assert [h["hook"] for h in active["hooks"]] == [hook["hook"]]
        assert deleted == {"hook": hook["hook"], "deleted": True} and not empty["hooks"]
        point, hit, _, regs, cleared = script(d,
            {"op": "breakpoint", "address": "1000:0108", "view": "execute" if lane == "dosbox" else "layered", "as": "end"},
            {"op": "run", "expect": "breakpoint", "timeout_ms": 10000},
            {"op": "delete-breakpoint", "breakpoint_id": "$end.breakpoint_id"},
            {"op": "registers"}, {"op": "layer-stack", "active": []})
        raw = hit["session"] if lane == "dosbox" else hit
        assert raw["stop_reason"]["breakpoint_id"] == point["breakpoint_id"]
        assert regs["project_address"] == "0x10108" and int(regs["general"]["eax"], 16) & 0xffff == 1
        assert cleared["active"] == [] and d.memory("1000:0100", length=len(image))["hex"] == image.hex()
        if lane != "dosbox":
            row, = hit["substitutions"]
            assert row["execution_bytes"] == "7403" and row["native_fetch"] is lane.startswith("native")
            if row["native_fetch"]:
                assert row["fetch"]["verified"] and row["fetch"]["substitution"]
    assert (tmp_path / "game/LOOP.COM").read_bytes() == image


def test_script_checkpoint_and_pending_trace(tmp_path, lane):
    # Wait for video initialization before saving. Stop before INC, after the first store.
    image = bytes.fromhex("eb0c 90 a30c01 40 a30c01 ebfe 0000") + WAIT_FOR_DOS_VIDEO + bytes.fromhex("b80900 ebdf")
    with machine(tmp_path, image.hex()) as p, launch(p, tmp_path / "game", lane) as d:
        _, _, _, saved, until, changed, loaded, restored, trace, regs, pending = script(d,
            {"op": "breakpoint", "address": "1000:0106", "as": "inc"},
            {"op": "run", "expect": "breakpoint", "timeout_ms": 10000},
            {"op": "delete-breakpoint", "breakpoint_id": "$inc.breakpoint_id"},
            {"op": "save-state", "as": "saved"},
            {"op": "trace-until", "until": {"kind": "mnemonic", "equals": "jmp"}, "max_steps": 2},
            {"op": "memory", "address": "1000:010c", "length": 2},
            {"op": "load-state", "artifact": "$saved.artifact"},
            {"op": "memory", "address": "1000:010c", "length": 2},
            {"op": "trace", "count": 2, "view": "before-last"},
            {"op": "registers"}, {"op": "memory", "address": "1000:010c", "length": 2})
        assert loaded["artifact"] == saved["artifact"] and saved["kind"] == "state"
        assert until["matched"] and until["exact_stop"] and until["steps"] == 2
        assert changed["hex"] == "0a00" and restored["hex"] == pending["hex"] == "0900"
        assert regs["project_address"] == "0x10107" and int(regs["general"]["eax"], 16) & 0xffff == 10
        assert trace["metadata"]["trace_window"]["pending_project_address"] == "0x10107"
        doc = exported(p, tmp_path, trace)
        # DOSBox-X includes the pending fetch in events. Rust-DOS records a
        # stopped observation separately, after its one completed fetch.
        if lane == "dosbox":
            prefix, last = doc["events"][:-1], doc["events"][-1]
        else:
            prefix, last = doc["events"], doc["pending"]
            assert last["native_fetch"] is False
        assert [e["project_address"] for e in prefix] == ["0x10106"]
        assert last["project_address"] == "0x10107"
        assert last["observation"]["instruction_completed"] is False
    assert (tmp_path / "game/LOOP.COM").read_bytes() == image


def test_script_compare_and_replace_or_explicit_dos_refusal(tmp_path, lane):
    image = bytes.fromhex("90ebfe").ljust(64, bytes(1)) + bytes.fromhex("1122")
    with machine(tmp_path, image.hex()) as p, launch(p, tmp_path / "game", lane) as d:
        original = d.registers()
        old = int(original["general"]["eax"], 16)
        new = old ^ 0xabcd
        memory = dict(op="write-memory", address="1000:0140", expected_hex="1122", data_hex="3412")
        registers = dict(op="write-registers", registers={"eax": dict(expected=old, value=new)})
        for step in (memory, registers):
            if lane == "dosbox":
                assert step["op"] not in d.script_operations
                with pytest.raises(ValueError, match="^Unsupported operations for this backend: " + step["op"] + "$"):
                    d.script(script=dict(format="fdisbull-script-1", steps=[step]))
                assert d.memory("1000:0140", length=2)["hex"] == "1122" and d.registers()["general"] == original["general"]
            else:
                result, = script(d, step)
                assert result["static_version_unchanged"] is True
                # The exact same expected value is now stale.
                stale = d.script(script=dict(format="fdisbull-script-1", steps=[step]))
                assert not stale["ok"] and stale["error"]["op"] == step["op"]
                assert "refused" in stale["error"]["message"]
        mem, regs = script(d, dict(op="memory", address="1000:0140", length=2), dict(op="registers"))
        assert mem["hex"] == ("1122" if lane == "dosbox" else "3412")
        assert int(regs["general"]["eax"], 16) == (old if lane == "dosbox" else new)
        assert regs["project_address"] == original["project_address"]
    assert (tmp_path / "game/LOOP.COM").read_bytes() == image
