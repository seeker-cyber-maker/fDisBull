#!/usr/bin/env python3
"""Independent authored QMP tests for opt-in v2 room transitions.

Synthetic resources only; no original game data. Guest execution is performed
by the designated native owner. SPDX-License-Identifier: GPL-2.0-or-later
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path
import tempfile

from test_native import QMP, CheckFailure, READY, BUDGET, RETURN, BLOCKED, expect
from test_multiglobal_native import bank


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def authored_room(entry: bytes = b"\x00", *, room_objects: int = 0, width: int = 320) -> bytes:
    """Minimal old-bundle v2 room with explicit entry bytecode, no objects."""
    data = bytearray(28)
    data[4:6] = width.to_bytes(2, "little")
    data[6:8] = (128).to_bytes(2, "little")
    data[20] = room_objects
    data[0x15] = 28
    data[0x1a:0x1c] = (29).to_bytes(2, "little") if entry else b"\0\0"
    data.append(0)  # Empty, explicitly present box table.
    data.extend(entry)
    data[:2] = len(data).to_bytes(2, "little")
    return bytes(data)


def fixture(directory: Path, scripts: dict[int, bytes], rooms: dict[int, bytes]) -> Path:
    manifest = bank(directory, scripts, count=max(16, max(scripts) + 1))
    data = json.loads(manifest.read_text())
    if rooms:
        data["counts"]["room"] = max(8, max(rooms) + 1)
    for ident, whole in sorted(rooms.items()):
        assert 0 < ident < data["counts"]["room"]
        rel = f"resources/room/{ident:03}.bin"
        path = directory / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(whole)
        data["resources"].append({"type": "room", "id": ident,
                                  "size": len(whole), "sha256": sha(whole), "path": rel})
    manifest.write_text(json.dumps(data, sort_keys=True) + "\n")
    return manifest


def fixture_only():
    import room_catalog
    room = authored_room(bytes.fromhex("461500"))
    with tempfile.TemporaryDirectory(prefix="room-authored-static-") as tmp:
        m = fixture(Path(tmp), {1: bytes.fromhex("720300")}, {3: room})
        data = json.loads(m.read_text())
        record = next(r for r in data["resources"] if r["type"] == "room")
        expect((record["size"], record["sha256"]), (len(room), sha(room)), "room receipt")
        source = {"version": 2, "code_sha256": sha(bytes.fromhex("720300")), "code_size": 3,
                  "profile": "amiga-v2-isolated", "manifest_sha256": sha(m.read_bytes()),
                  "source_receipt_sha256": data["source_receipt_sha256"], "script_id": 1}
        bound = {"type": "room", "id": 3, "size": len(room), "available": True, "sha256": sha(room)}
        parsed = room_catalog.inspect_room_catalog(room, room_id=3, source=source, resource_entry=bound)
        expect((parsed["room_scripts"]["entry"]["offset"], parsed["room_scripts"]["entry"]["size"]),
               (29, 3), "room entry exact span")



def snapshot(q: QMP) -> dict:
    return json.loads(q.get("scumm-room-json"))


def run_case(binary: Path, scripts: dict[int, bytes], rooms: dict[int, bytes], mask: int, check, *, log_in_asm=False):
    with tempfile.TemporaryDirectory(prefix="scumm-room-native-") as tmp:
        manifest = fixture(Path(tmp), scripts, rooms)
        try:
            with QMP(binary, 2, scripts[1], 10, resource_manifest=manifest,
                     root_slot=True, multi_global=True, room_transitions=True,
                     log_in_asm=log_in_asm) as q:
                q.set("scumm-observation-mask", mask)
                q.set("scumm-observation-capacity", 4096)
                check(q, rooms)
        except Exception as exc:
            raise CheckFailure(f"{check.__name__} mask={mask}: {type(exc).__name__}: {exc}") from exc


def start(q: QMP):
    q.set("scumm-root-pass", True)
    return q.run()


def complete(q: QMP, rooms):
    state = start(q)
    room = snapshot(q)
    expect((room["scope"], room["full_engine_transition"], room["rendering_initialized"]),
           ("initial-headless-empty-room", False, False), "bounded native room scope")
    expect((room["target_room"], room["target_sha256"], room["current_room"], room["complete"]),
           (3, sha(rooms[3]), 3, True), "source-bound admitted and committed room")
    expect((state["vars"][40], state["vars"][41], state["vars"][42]), (13, 3, 3),
           "entry sees published room variables before global5 and caller effects")
    expect((state["vars"][4], state["vars"][36], state["vars"][2]), (3, 3, 0),
           "v2 room variables published without v3 ego placement")
    expect((state["vars"][23], state["vars"][24], state["vars"][44], state["vars"][45]),
           (160, 160, 160, 160), "entry sees v2 camera limits before execution")
    expect(state["status"], RETURN, "caller returns after room transition")
    entry = bytes.fromhex("9a29049a2a249a2c179a2d181a28050000")
    expect(room["entry_sha256"], sha(entry), "entry span identity")
    expect((room["entry_offset"], room["entry_size"]), (29, len(entry)), "entry extent")
    if q.get("scumm-observation-mask") & 1:
        records = [x for x in q.trace() if x["channel"] == 0]
        # loadRoom commits once; any continuation must never duplicate it.
        load = [x for x in records if x["opcode"] == 0x72 and x["script_id"] == 1]
        expect(len(load), 1, "loadRoom retires exactly once")
        entry_events = [x for x in records if x.get("source_kind") == "room_entry"]
        global_events = [x for x in records if x.get("source_kind") == "global_script" and x["script_id"] == 5]
        expect(bool(entry_events) and bool(global_events), True, "entry and global5 separately identified")
        expect((entry_events[0]["room_id"], entry_events[0]["room_sha256"],
                entry_events[0]["code_sha256"], entry_events[0]["body_offset"]),
               (3, sha(rooms[3]), sha(entry), 29), "entry source identity")
        expect(entry_events[-1]["seq"] < global_events[0]["seq"], True, "entry precedes global5")
    for reset in ("scumm-restart", "system_reset"):
        if reset == "system_reset": q.reset()
        else: q.set(reset, True)
        reset_room = snapshot(q)
        expect((reset_room["current_room"], reset_room["complete"], q.state()["vars"][40]),
               (0, False, 0), f"{reset} clears room and effects")


def absent_or_invalid(q: QMP, rooms):
    before = q.state()
    after = start(q)
    room = snapshot(q)
    expect(after["status"], BLOCKED, "invalid/absent room blocks")
    expect((after["pc"], after["retired"]), (0, 0), "loadRoom not retired on admission failure")
    expect((room["current_room"], room["complete"]), (0, False), "no room published")
    expect((after["vars"][4], after["vars"][36]), (0, 0), "preflight preserves room variables")
    expect(after["vars"], before["vars"], "no shared variable effects")
    expect(q.run()["status"], BLOCKED, "blocked transition remains latched")
    q.command("qom-set", {"path": q.cpu_path, "property": "scumm-root-pass", "value": True}, error=True)


def objects_incomplete(q: QMP, rooms):
    after = start(q)
    room = snapshot(q)
    expect(after["status"], BLOCKED, "unimplemented object instantiation blocks")
    expect((room["phase"], room["target_room"], room["target_sha256"], room["current_room"], room["complete"]),
           ("instantiate_objects", 3, sha(rooms[3]), 0, False), "validated target remains uncommitted")
    expect((after["pc"], after["retired"]), (0, 0), "unsupported phase does not retire caller")
    expect((after["vars"][4], after["vars"][36]), (0, 0), "preflight does not publish room variables")


def blocked_entry(q: QMP, rooms):
    after = start(q)
    room = snapshot(q)
    expect(after["status"], BLOCKED, "unsupported entry operation blocks")
    expect(room["complete"], False, "blocked entry cannot complete transition")
    expect(after["vars"][40], 1, "entry prefix ran once; caller did not")
    again = q.run()
    expect((again["status"], again["vars"][40]), (BLOCKED, 1), "cont cannot repeat committed entry")
    q.command("qom-set", {"path": q.cpu_path, "property": "scumm-root-pass", "value": True}, error=True)
    expect(q.state()["vars"][40], 1, "new pass cannot bypass blocked entry")
    q.set("scumm-restart", True)
    expect((q.state()["status"], q.state()["vars"][40]), (READY, 0), "restart clears blocked entry")


def budget_entry(q: QMP, rooms):
    q.set("scumm-step-budget", 1)
    q.set("scumm-root-pass", True)
    snapshots = []
    for _ in range(20):
        state = q.run()
        snapshots.append((state["status"], snapshot(q)))
        if state["status"] != BUDGET: break
    else: raise CheckFailure("budgeted transition did not finish")
    expect(any(x[0] == BUDGET for x in snapshots), True, "budget stopped execution")
    expect((state["vars"][40], snapshot(q)["complete"]), (13, True),
           "budget resume commits each transition effect once")


def global_survives(q: QMP, rooms):
    state = start(q)
    expect((state["vars"][40], state["vars"][43]), (13, 2),
           "yielded global survives room entry and later same-pass visit")
    slots = json.loads(q.get("scumm-root-json"))["slots"]
    expect(any(slot["script_id"] == 2 for slot in slots), True, "global slot retained")


def variable_room(q: QMP, rooms):
    state = start(q)
    expect((snapshot(q)["target_room"], state["vars"][40]), (3, 13),
           "one-byte variable-form loadRoom preserves framing")


def room_global_identity(q: QMP, rooms):
    state = start(q)
    expect((state["vars"][40], state["vars"][43]), (13, 1), "global 3 and room 3 both execute")
    events = [r for r in q.trace() if r["channel"] == 0 and r["pc"] == 0]
    entry = [r for r in events if r.get("source_kind") == "room_entry" and r.get("room_id") == 3]
    glob = [r for r in events if r.get("source_kind") == "global_script" and r["script_id"] == 3]
    expect((len(entry) > 0, len(glob) > 0), (True, True), "room 3 and global 3 identities coexist at PC0")
    expect(entry[0]["code_sha256"] != glob[0]["code_sha256"], True,
           "same room/global numeric ID uses distinct code banks")


def external_stop_entry(q: QMP, rooms):
    # Entry loops forever at PC 0; explicitly stopping it must preserve the
    # staged phase and caller. This does not model an original game loop.
    q.set("scumm-step-budget", 1000000000)
    q.set("scumm-root-pass", True)
    q.command("cont")
    q.command("stop")
    room = snapshot(q)
    expect((room["phase"], room["caller_script"], room["caller_pc"], room["complete"]),
           ("entry", 1, 0, False), "external stop preserves pending caller and phase")
    q.command("cont")
    q.command("stop")
    again = snapshot(q)
    expect((again["phase"], again["caller_script"], again["caller_pc"]),
           ("entry", 1, 0), "resume remains in same entry")
    q.set("scumm-restart", True)
    expect((snapshot(q)["current_room"], snapshot(q)["complete"]), (0, False),
           "restart clears paused room transaction")


def room5_global5_identity(q: QMP, rooms):
    state = start(q)
    expect(state["vars"][40], 12, "room5 entry and global5 both execute in order")
    events = [r for r in q.trace() if r["channel"] == 0 and r["pc"] == 0]
    entry = next(r for r in events if r.get("source_kind") == "room_entry" and r.get("room_id") == 5)
    glob = next(r for r in events if r.get("source_kind") == "global_script" and r["script_id"] == 5)
    expect((entry["opcode"], glob["opcode"]), (0x1a, 0x5a), "distinct room5/global5 opcodes")
    expect(entry["code_sha256"] != glob["code_sha256"], True, "room5/global5 separate code identities")
    expect(entry["seq"] < glob["seq"], True, "entry precedes global5")


def fault_entry(q: QMP, rooms):
    state = start(q)
    room = snapshot(q)
    expect((state["status"], state["fault_opcode"], room["complete"]), (5, 0x54, False),
           "unknown entry opcode faults without false completion")
    expect(state["vars"][40], 1, "entry prefix executes once")
    again = q.run()
    expect((again["status"], again["vars"][40]), (5, 1), "fault remains latched")
    q.command("qom-set", {"path": q.cpu_path, "property": "scumm-root-pass", "value": True}, error=True)
    expect(q.state()["vars"][40], 1, "new pass cannot repeat faulted entry")


def nested_room(q: QMP, rooms):
    state = start(q)
    room = snapshot(q)
    expect((state["status"], room["complete"]), (BLOCKED, False), "nested room request stays incomplete")
    expect(q.run()["status"], BLOCKED, "nested transition boundary remains latched")


def missing_global5(q: QMP, rooms):
    state = start(q)
    room = snapshot(q)
    expect((state["status"], room["complete"]), (BLOCKED, False), "missing global5 cannot complete")
    expect(q.run()["status"], BLOCKED, "missing global5 remains latched")



def room_id_not_narrowed(q: QMP, rooms):
    state = start(q)
    room = snapshot(q)
    expect((state["status"], state["pc"], state["retired"]), (BLOCKED, 4, 1),
           "room 258 blocks without narrowing to room 2")
    expect((room["target_room"], room["current_room"], room["complete"]), (258, 0, False),
           "receipt retains full requested room identity")
    expect((state["vars"][4], state["vars"][36]), (0, 0), "rejected target not published")


def room_indirect_bad_index(q: QMP, rooms):
    state = start(q)
    expect((state["status"], state["fault"], state["pc"], state["retired"]), (5, 5, 4, 1),
           "indirect variable index 256 faults before room request")
    expect((snapshot(q)["current_room"], snapshot(q)["complete"]), (0, False),
           "invalid indirect index leaves room unchanged")


def room_bank_in_asm(q: QMP, rooms):
    state = start(q)
    expect(state["vars"][40], 5, "room entry move executed")
    assert q.log_path is not None
    log = q.log_path.read_text()
    if "unable to read memory" in log:
        raise CheckFailure("room-bank in_asm could not read guest code: " + log[-4000:])
    insns = re.findall(r"^OBJD-T: ([0-9a-f]+)\s*$", log, re.MULTILINE)
    for encoded in ("7205", "1a280500", "80"):
        expect(encoded in insns, True, "QEMU fetched distinct source instruction " + encoded)
    records = [r for r in q.trace() if r["channel"] == 0 and r["pc"] == 0]
    actual = {(r.get("source_kind"), r["bytes"]) for r in records}
    for expected in (("global_script", "7205"), ("room_entry", "1a280500"),
                     ("global_script", "80")):
        expect(expected in actual, True, "PC0 distinct source identity " + repr(expected))


def room_entry_cross_page(q: QMP, rooms):
    state = start(q)
    expect(state["vars"][40], 0x1234, "cross-page ENCD instruction executed")
    assert q.log_path is not None
    log = q.log_path.read_text()
    if "unable to read memory" in log:
        raise CheckFailure("room entry cross-page fetch failed: " + log[-4000:])
    insns = re.findall(r"^OBJD-T: ([0-9a-f]+)\s*$", log, re.MULTILINE)
    expect("1a283412" in insns, True, "QEMU fetched cross-page ENCD instruction")
    records = [r for r in q.trace() if r["channel"] == 0 and r.get("source_kind") == "room_entry"
               and r["pc"] == 4094]
    expect([(r["bytes"], r["size"]) for r in records], [("1a283412", 4)],
           "cross-page ENCD source and instruction identity")


def room_mapper_boundary(q: QMP, rooms):
    before = q.state()
    state = start(q)
    room = snapshot(q)
    runtime = json.loads(q.get("scumm-runtime-json"))
    expect((state["status"], state["pc"], state["retired"]), (BLOCKED, 0, 0),
           "mapped room 130 blocks before loadRoom retirement")
    expect((room["target_room"], room["current_room"], room["complete"], room["blocked_reason"]),
           (130, 0, False, "room_mapper_required"), "mapper-dependent identity retained")
    expect(runtime["blocked_reason"], "room_mapper_required", "runtime mapper reason")
    expect((state["vars"][4], state["vars"][36]), (0, 0), "mapped room not published")
    expect(state["vars"], before["vars"], "mapper boundary has no variable effects")


def wide_room_camera(q: QMP, rooms):
    state = start(q)
    expect((state["vars"][23], state["vars"][24], state["vars"][44], state["vars"][45]),
           (160, 480, 160, 480), "wide-room camera bounds visible during entry")
    expect(state["vars"][2], 0, "plain v2 loadRoom preserves ego placement variable")
    expect(state["vars"][40], 13, "entry/global5/caller continue after camera setup")

def startup_rejections(binary: Path):
    with tempfile.TemporaryDirectory(prefix="room-invalid-start-") as tmp:
        code = Path(tmp) / "code.bin"
        code.write_bytes(b"\0")
        for machine in ("scumm-test,version=2,room-transitions=on",
                        "scumm-test,version=2,root-slot=on,room-transitions=on",
                        "scumm-test,version=1,root-slot=on,multi-global=on,room-transitions=on"):
            proc = subprocess.run([str(binary), "-M", machine, "-kernel", str(code),
                "-accel", "tcg,thread=single", "-display", "none", "-nodefaults"],
                capture_output=True, timeout=10, check=False)
            expect(proc.returncode != 0, True, "invalid room profile rejected: " + machine)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--qemu", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--fixture-only", action="store_true")
    args = parser.parse_args()
    fixture_only()
    if args.fixture_only:
        print("authored room fixture verified; no guest launched")
        return
    if args.qemu is None or args.output is None:
        parser.error("--qemu and --output required unless --fixture-only")
    # ENCD sets var40=5; global 5 adds 7; caller increments it after load.
    scripts = {1: bytes.fromhex("7203462800"), 5: bytes.fromhex("5a28070000")}
    room = authored_room(bytes.fromhex("9a29049a2a249a2c179a2d181a28050000"))
    for mask in range(4):
        run_case(args.qemu, scripts, {3: room}, mask, complete)
    run_case(args.qemu, scripts, {}, 3, absent_or_invalid)
    malformed = bytearray(room); malformed[0x1a:0x1c] = (65535).to_bytes(2, "little")
    run_case(args.qemu, scripts, {3: bytes(malformed)}, 3, absent_or_invalid)
    from test_room_catalog import room_fixture
    run_case(args.qemu, scripts, {3: room_fixture()}, 3, objects_incomplete)
    run_case(args.qemu, scripts, {3: authored_room(bytes.fromhex("4628d800"))}, 3, blocked_entry)
    run_case(args.qemu, scripts, {3: room}, 3, budget_entry)
    run_case(args.qemu, {1: bytes.fromhex("42027203462800"),
                         2: bytes.fromhex("462b80462b00"), 5: scripts[5]},
             {3: room}, 3, global_survives)
    run_case(args.qemu, {1: bytes.fromhex("1a2c0300f22c462800"), 5: scripts[5]},
             {3: room}, 3, variable_room)
    run_case(args.qemu, {1: bytes.fromhex("42037203462800"),
                         3: bytes.fromhex("462b8000"), 5: scripts[5]},
             {3: room}, 3, room_global_identity)
    run_case(args.qemu, scripts, {3: authored_room(bytes.fromhex("18fdff"))}, 0, external_stop_entry)
    run_case(args.qemu, {1: bytes.fromhex("720500"), 5: scripts[5]},
             {5: authored_room(bytes.fromhex("1a28050000"))}, 3, room5_global5_identity)
    run_case(args.qemu, scripts, {3: authored_room(bytes.fromhex("462854"))}, 3, fault_entry)
    run_case(args.qemu, {1: bytes.fromhex("720000"), 5: scripts[5]}, {}, 3, absent_or_invalid)
    run_case(args.qemu, scripts, {3: authored_room(bytes.fromhex("720400")),
                                  4: authored_room()}, 3, nested_room)
    run_case(args.qemu, {1: scripts[1]}, {3: room}, 3, missing_global5)
    run_case(args.qemu, {1: bytes.fromhex("1a2c0201f22c00"), 5: scripts[5]},
             {2: room}, 3, room_id_not_narrowed)
    run_case(args.qemu, {1: bytes.fromhex("1a0e0001f20e00"), 5: scripts[5]},
             {3: room}, 3, room_indirect_bad_index)
    run_case(args.qemu, {1: bytes.fromhex("720500"), 5: bytes.fromhex("8000")},
             {5: authored_room(bytes.fromhex("1a28050000"))}, 3, room_bank_in_asm, log_in_asm=True)
    cross_entry = bytes.fromhex("18fb0f") + bytes(4094 - 3) + bytes.fromhex("1a28341200")
    run_case(args.qemu, {1: bytes.fromhex("720300"), 5: b"\0"},
             {3: authored_room(cross_entry)}, 3, room_entry_cross_page, log_in_asm=True)
    run_case(args.qemu, {1: bytes.fromhex("728200"), 5: scripts[5]},
             {130: room}, 3, room_mapper_boundary)
    run_case(args.qemu, scripts, {3: authored_room(bytes.fromhex("9a29049a2a249a2c179a2d181a28050000"), width=640)},
             3, wide_room_camera)
    startup_rejections(args.qemu)
    args.output.write_text(json.dumps({"passed": True, "masks": [0, 1, 2, 3],
        "cases": ["complete_reset", "absent", "invalid", "objects_incomplete", "blocked_entry", "budget_entry", "global_survives", "variable_room", "room_global_identity", "external_stop_entry", "room5_global5_identity",
                  "fault_entry", "room0", "nested_room", "missing_global5", "room_id_not_narrowed", "room_indirect_bad_index", "room_bank_in_asm", "room_entry_cross_page", "room_mapper_boundary", "wide_room_camera", "startup_rejections"]}) + "\n")
    print("authored room native checks passed")


if __name__ == "__main__":
    main()
