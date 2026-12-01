#!/usr/bin/env python3
"""Authored multi-global scheduling checks through the QEMU machine and QMP.

Only synthetic resources are used. Run on an owned Linux QEMU host; this file
never downloads, publishes, or consumes game data. A pass is not evidence of
full SCUMM compatibility. SPDX-License-Identifier: GPL-2.0-or-later
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import tempfile
from pathlib import Path

from test_native import QMP, READY, BUDGET, RETURN, WAIT, CheckFailure, expect


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def bank(directory: Path, scripts: dict[int, bytes], *, count: int = 16) -> Path:
    """Create independently authored old-bundle script resources and receipt."""
    assert 1 in scripts and all(0 < i < count for i in scripts)
    records = []
    for ident, code in sorted(scripts.items()):
        whole = (len(code) + 4).to_bytes(2, "little") + b"\x91\xa2" + code
        relative = f"resources/script/{ident:03}.bin"
        path = directory / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(whole)
        records.append({"type": "script", "id": ident, "size": len(whole),
                        "sha256": sha(whole), "path": relative})
    manifest = {"schema": "fdisbull-scumm-v2-resources-1",
                "profile": "amiga-v2-isolated",
                "source_receipt_sha256": sha(b"authored multi-global fixture"),
                "script_id": 1, "code_sha256": sha(scripts[1]),
                "counts": {"costume": 8, "room": 8, "script": count, "sound": 8},
                "resources": records}
    path = directory / "manifest.json"
    path.write_text(json.dumps(manifest, sort_keys=True) + "\n")
    return path


def run_case(binary: Path, scripts: dict[int, bytes], mask: int, case, *, log_in_asm=False):
    with tempfile.TemporaryDirectory(prefix="scumm-multi-fixture-") as directory:
        manifest = bank(Path(directory), scripts, count=max(16, max(scripts) + 1))
        try:
            with QMP(binary, 2, scripts[1], 10, resource_manifest=manifest,
                     root_slot=True, multi_global=True, log_in_asm=log_in_asm) as q:
                q.set("scumm-observation-mask", mask)
                case(q)
        except Exception as exc:
            raise CheckFailure(f"{case.__name__} mask={mask}: {type(exc).__name__}: {exc}") from exc


def pass_once(q: QMP):
    q.set("scumm-root-pass", True)
    return q.run()


def child_return(q: QMP):
    # Child executes before the instruction after runScript; both write var 20.
    result = pass_once(q)
    expect(result["vars"][20], 2, "child return then parent continuation")
    expect(result["status"], RETURN, "root returns after child")
    resources = json.loads(q.get("scumm-runtime-json"))["resources"]
    child = next(r for r in resources if r["type"] == "script" and r["id"] == 2)
    expect(child["resident"], True, "admitted child remains resident in runtime snapshot")
    for reset in ("scumm-restart", "system_reset"):
        if reset == "system_reset":
            q.reset()
        else:
            q.set(reset, True)
        expect(q.state()["vars"][20], 0, f"{reset} clears shared variables")
        expect(pass_once(q)["vars"][20], 2, f"{reset} reproduces execution")


def child_yield(q: QMP):
    result = pass_once(q)
    # Child increments once immediately, yields, and gets its later higher-slot
    # visit in the same pass after the root yields. Parent must also continue.
    expect((result["vars"][20], result["vars"][21]), (1, 2),
           "yielding child and parent continue in pass order")



def lower_slot_deferred(q: QMP):
    # Slot 2 completes before slot 3 starts script 4 into that freed slot.
    # The new child executes immediately up to yield, but its slot was already
    # visited this pass, so its continuation must wait until the next pass.
    first = pass_once(q)
    expect(first["vars"][23], 1, "reused lower slot executes only immediate prefix")
    second = pass_once(q)
    expect(second["vars"][23], 2, "lower-slot continuation deferred one pass")


def duplicate_script(q: QMP):
    # Two starts of the same non-recursive script restart it, leaving just one
    # yielded continuation. Two immediate increments plus one later slot visit.
    result = pass_once(q)
    expect(result["vars"][21], 3, "duplicate ID replaces old continuation")


def zero_script(q: QMP):
    result = pass_once(q)
    expect((result["vars"][20], result["status"]), (1, RETURN),
           "zero script ID is a no-op and parent continues")


def budget_switches(q: QMP):
    # A budget is charged across context switches; cont resumes the same pass.
    q.set("scumm-step-budget", 1)
    q.set("scumm-root-pass", True)
    observed = []
    for _ in range(12):
        state = q.run()
        observed.append((state["status"], state["vars"][20], state["vars"][21]))
        if state["status"] != BUDGET:
            break
    else:
        raise CheckFailure(f"budgeted script did not stop: {observed!r}")
    expect((state["vars"][20], state["vars"][21]), (1, 1),
           "budget continuation preserves cross-script state")
    expect(len(observed) > 1, True, "budget paused execution across a switch")


def absent_script(q: QMP):
    before = q.state()
    after = pass_once(q)
    expect((after["status"], after["pc"], after["retired"]), (6, 0, 0),
           "absent script blocks before committing start")
    expect(after["vars"], before["vars"], "absent script leaves variables intact")
    runtime = json.loads(q.get("scumm-runtime-json"))
    expect(runtime["blocked_reason"], "resource_bytes_unavailable", "missing resource reason")


def identity_and_consumer(q: QMP):
    # Root's runScript and child's increment both execute at PC zero. The same
    # address must not collapse identity or cause a legacy packet to accept it.
    pass_once(q)
    events = json.loads(q.get("scumm-events-json"))
    expect(events["schema"], "fdisbull-scumm-multiglobal-events-1", "mixed event schema")
    at_zero = [r for r in events["records"] if r["channel"] == 0 and r["pc"] == 0]
    identities = {(r["script_id"], r["code_sha256"]) for r in at_zero}
    expect(identities, {(1, sha(bytes.fromhex("420200"))),
                        (2, sha(bytes.fromhex("461500")))}, "same-PC source identity")
    from processor_scene import build_scene_packet, SceneInputError
    scene = json.loads(q.get("scumm-scene-json"))
    try:
        build_scene_packet(code=bytes.fromhex("420200"), scene=scene, events=events)
    except SceneInputError:
        pass
    else:
        raise CheckFailure("legacy single-source scene consumer accepted mixed-source capture")


def root_name_survives_child(q: QMP):
    # Root name is set before the short child is entered. Stop at the call
    # boundary; scene must retain root bytes even while another code is active.
    q.set("scumm-step-budget", 2)
    q.set("scumm-root-pass", True)
    q.run()
    scene = json.loads(q.get("scumm-scene-json"))
    name = scene["actors"][2]["name"]
    root_code = bytes.fromhex("13020003") + b"RootName\0" + bytes.fromhex("420200")
    expect((name["bytes"], name["script_id"], name["code_sha256"]),
           (b"RootName".hex(), 1, sha(root_code)),
           "root actor name remains source-bound across child switch")


def child_name_rejected(q: QMP):
    before = json.loads(q.get("scumm-scene-json"))
    after = pass_once(q)
    scene = json.loads(q.get("scumm-scene-json"))
    expect(after["status"], 6, "unsupported child actor name blocks")
    expect(scene["actors"][2]["name"], before["actors"][2]["name"],
           "rejected child name cannot corrupt root-bound state")
    expect(after["vars"][20], 0, "parent did not continue past blocked child")
    again = q.run()
    expect((again["status"], again["vars"][20]), (6, 0),
           "cont cannot bypass child boundary")
    q.command("qom-set", {"path": q.cpu_path, "property": "scumm-root-pass",
                           "value": True}, error=True)
    expect(q.state()["vars"][20], 0, "new pass cannot bypass child boundary")
    q.set("scumm-restart", True)
    expect((q.state()["status"], q.state()["vars"][20]), (READY, 0),
           "explicit restart clears terminal child boundary")


def child_actor_effect(q: QMP):
    result = pass_once(q)
    # Public actor scene is authoritative for the supported placement effect.
    scene = json.loads(q.get("scumm-scene-json"))
    expect((scene["actors"][2]["x"], scene["actors"][2]["y"]), (5, 6),
           "child actor placement survives return")
    expect(result["vars"][20], 1, "parent continues after child actor effect")


def self_restart(q: QMP):
    # Starting oneself non-recursively replaces the calling slot. A stale
    # continuation would execute increment, which is forbidden here.
    q.set("scumm-step-budget", 8)
    q.set("scumm-root-pass", True)
    result = q.run()
    expect((result["status"], result["vars"][20]), (BUDGET, 0),
           "self-restart cannot resume replaced caller")


def variable_start(q: QMP):
    result = pass_once(q)
    expect((result["vars"][20], result["vars"][21], result["vars"][22]), (2, 3, 1),
           "one-byte C2 indices 14-16 resolve indirectly and preserve framing")


def indirect_out_of_range(q: QMP):
    result = pass_once(q)
    expect((result["status"], result["fault"], result["pc"], result["retired"]),
           (5, 5, 4, 1), "indirect index 256 faults before start")
    expect(result["vars"][21], 0, "bad indirect start did not execute child")


def script_id_not_narrowed(q: QMP):
    result = pass_once(q)
    expect((result["status"], result["pc"], result["retired"]), (6, 4, 1),
           "16-bit script value 258 is not narrowed to 2")
    expect(result["vars"][21], 0, "narrowing must not execute script 2")
    expect(json.loads(q.get("scumm-runtime-json"))["blocked_reason"],
           "resource_bytes_unavailable", "out-of-range script is unavailable")


def slot_limit(q: QMP):
    result = pass_once(q)
    expect(result["status"], 6, "64th live script is blocked")
    snapshot = json.loads(q.get("scumm-root-json"))
    live = [slot for slot in snapshot["slots"] if slot["status"] == 1]
    expect(len(live), 63, "63 live slots retained")
    expect({slot["script_id"] for slot in live}, set(range(1, 64)),
           "slot exhaustion retains all admitted scripts")
    root_slot = next(slot for slot in snapshot["slots"] if slot["script_id"] == 1)
    # Retired is a global watermark: 62 root starts plus 62 child yields.
    expect(snapshot["retired_is_global"], True, "slot retirement watermark semantics")
    expect((root_slot["pc"], root_slot["retired"]), (124, 124),
           "over-limit start did not retire")
    expect(all(slot["generation"] > 0 for slot in live), True,
           "live slots have generation identities")
    resources = json.loads(q.get("scumm-runtime-json"))["resources"]
    candidate = next((r for r in resources if r["type"] == "script" and r["id"] == 64), None)
    if candidate is not None:
        expect(candidate["resident"], False, "rejected script not made resident")
    expect(q.run()["status"], 6, "slot exhaustion remains latched")


def nesting_limit(q: QMP):
    # Contract: 16 nested children beyond root; script 17's attempt to start
    # script 18 exceeds that cap and must leave its start unretired.
    result = pass_once(q)
    expect(result["status"], 6, "17th nested child is blocked")
    snapshot = json.loads(q.get("scumm-root-json"))
    slots = snapshot["slots"]
    present = {slot["script_id"] for slot in slots if slot["status"] == 1}
    expect(present, set(range(1, 18)), "nesting limit preserves admitted slots")
    leaf = next(slot for slot in slots if slot["script_id"] == 17)
    expect(snapshot["retired_is_global"], True, "nested retirement watermark semantics")
    # The 16 successful ancestor starts are the global retirement watermark.
    expect((leaf["pc"], leaf["retired"]), (0, 16), "over-limit nested start unretired")
    expect(all(slot["generation"] > 0 for slot in slots if slot["status"] == 1),
           True, "nested slots have generation identities")
    resources = json.loads(q.get("scumm-runtime-json"))["resources"]
    candidate = next((r for r in resources if r["type"] == "script" and r["id"] == 18), None)
    if candidate is not None:
        expect(candidate["resident"], False, "over-limit nested target not resident")
    expect(q.run()["status"], 6, "nested admission failure remains latched")


def instruction_fetch_banks(q: QMP):
    # Both scripts start at logical PC 0 but their first instructions have
    # different bytes and lengths. QEMU's generic in_asm disassembly reads the
    # translated guest pages, independently of the emitted SCUMM trace.
    result = pass_once(q)
    expect(result["vars"][21], 0x1234, "child four-byte instruction executed")
    assert q.log_path is not None
    log = q.log_path.read_text()
    if "unable to read memory" in log:
        raise CheckFailure("in_asm cannot read translated code: " + log[-4000:])
    instructions = re.findall(r"^OBJD-T: ([0-9a-f]+)\s*$", log, re.MULTILINE)
    expect("4202" in instructions, True, "root two-byte start fetched by QEMU")
    expect("1a153412" in instructions, True, "child four-byte move fetched by QEMU")
    records = [r for r in json.loads(q.get("scumm-events-json"))["records"]
               if r["channel"] == 0 and r["pc"] == 0]
    expect({(r["script_id"], r["bytes"]) for r in records},
           {(1, "4202"), (2, "1a153412")}, "same logical PC has distinct fetched instructions")


def child_cross_page(q: QMP):
    # Child jump PC 0 -> 4094, then a four-byte move spans two 4 KiB pages.
    result = pass_once(q)
    expect(result["vars"][21], 0x1234, "cross-page child move executed")
    assert q.log_path is not None
    log = q.log_path.read_text()
    if "unable to read memory" in log:
        raise CheckFailure("child in_asm cannot read cross-page bytes: " + log[-4000:])
    instructions = re.findall(r"^OBJD-T: ([0-9a-f]+)\s*$", log, re.MULTILINE)
    expect("1a153412" in instructions, True, "in_asm fetched child cross-page instruction")
    records = [r for r in json.loads(q.get("scumm-events-json"))["records"]
               if r["channel"] == 0 and r["script_id"] == 2 and r["pc"] == 4094]
    expect([(r["bytes"], r["size"]) for r in records], [("1a153412", 4)],
           "trace identifies exact child cross-page instruction")

def fixture_self_check():
    with tempfile.TemporaryDirectory(prefix="scumm-multi-static-") as directory:
        p = bank(Path(directory), {1: b"\x00", 2: b"\x80\x00"})
        obj = json.loads(p.read_text())
        expect(len(obj["resources"]), 2, "authored bank resource count")
        for item in obj["resources"]:
            data = (p.parent / item["path"]).read_bytes()
            expect((len(data), sha(data)), (item["size"], item["sha256"]),
                   "authored resource receipt")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--qemu", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--fixture-only", action="store_true")
    args = parser.parse_args()
    fixture_self_check()
    if args.fixture_only:
        print("authored multi-global fixture checks passed; no guest launched")
        return
    if args.qemu is None or args.output is None:
        parser.error("--qemu and --output are required unless --fixture-only")
    # 0x46 increments a variable, 0x42 starts a global, 0x80 yields.
    # Parent sets var20 to 1 after the child sets it to 1; increment makes 2.
    for mask in range(4):
        run_case(args.qemu, {1: bytes.fromhex("4202461400"),
                             2: bytes.fromhex("461400")}, mask, child_return)
        run_case(args.qemu, {1: bytes.fromhex("420246148000"),
                             2: bytes.fromhex("461580461500")}, mask, child_yield)
    run_case(args.qemu, {1: bytes.fromhex("420242038000"),
                         2: bytes.fromhex("8000"),
                         3: bytes.fromhex("80420400"),
                         4: bytes.fromhex("461780461700")}, 3, lower_slot_deferred)
    run_case(args.qemu, {1: bytes.fromhex("420242028000"),
                         2: bytes.fromhex("461580461500")}, 3, duplicate_script)
    run_case(args.qemu, {1: bytes.fromhex("4200461400")}, 3, zero_script)
    run_case(args.qemu, {1: bytes.fromhex("4202461400"),
                         2: bytes.fromhex("461500")}, 3, budget_switches)
    run_case(args.qemu, {1: bytes.fromhex("420200")}, 3, absent_script)
    run_case(args.qemu, {1: bytes.fromhex("420200"),
                         2: bytes.fromhex("461500")}, 3, identity_and_consumer)
    run_case(args.qemu, {1: bytes.fromhex("13020003") + b"RootName\0" + bytes.fromhex("420200"),
                         2: bytes.fromhex("8000")}, 3, root_name_survives_child)
    run_case(args.qemu, {1: bytes.fromhex("4202461400"),
                         2: bytes.fromhex("13020003") + b"Child\0" + b"\0"}, 3, child_name_rejected)
    run_case(args.qemu, {1: bytes.fromhex("4202461400"),
                         2: bytes.fromhex("0102050600")}, 3, child_actor_effect)
    run_case(args.qemu, {1: bytes.fromhex("4201461400")}, 3, self_restart)
    run_case(args.qemu, {1: bytes.fromhex("1a1402001a0e14001a0f14001a101400c20ec20fc210461600"),
                         2: bytes.fromhex("461500")}, 3, variable_start)
    run_case(args.qemu, {1: bytes.fromhex("1a0e0001c20e00"),
                         2: bytes.fromhex("461500")}, 3, indirect_out_of_range)
    run_case(args.qemu, {1: bytes.fromhex("1a140201c21400"),
                         2: bytes.fromhex("461500")}, 3, script_id_not_narrowed)
    slot_scripts = {1: b"".join(bytes((0x42, n)) for n in range(2, 65)) + b"\0"}
    slot_scripts.update({n: bytes.fromhex("8000") for n in range(2, 65)})
    run_case(args.qemu, slot_scripts, 3, slot_limit)
    nested_scripts = {n: bytes((0x42, n + 1, 0x00)) for n in range(1, 18)}
    nested_scripts[18] = b"\0"
    run_case(args.qemu, nested_scripts, 3, nesting_limit)
    run_case(args.qemu, {1: bytes.fromhex("420200"),
                         2: bytes.fromhex("1a15341200")}, 3,
             instruction_fetch_banks, log_in_asm=True)
    cross_child = bytes.fromhex("18fb0f") + bytes(4094 - 3) + bytes.fromhex("1a15341200")
    run_case(args.qemu, {1: bytes.fromhex("420200"), 2: cross_child}, 3,
             child_cross_page, log_in_asm=True)
    args.output.write_text(json.dumps({"passed": True, "masks": [0, 1, 2, 3],
        "cases": ["child_return_reset", "child_yield", "lower_slot_deferred",
                  "duplicate_script", "zero_script", "budget_switches", "absent_script",
                  "identity_and_consumer", "root_name_survives_child", "child_name_rejected",
                  "child_actor_effect", "self_restart", "variable_start",
                  "indirect_out_of_range", "script_id_not_narrowed", "slot_limit", "nesting_limit", "instruction_fetch_banks", "child_cross_page"]}) + "\n")
    print("multi-global native checks passed")


if __name__ == "__main__":
    main()
