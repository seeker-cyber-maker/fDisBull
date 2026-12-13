"""One debugger script grammar for DOSBox-X and both stock Rust-DOS profiles."""

import os

import pytest

from fdisbull.project import Project


# Reserve a private stack inside the COM image so a source memory read can
# inspect both live return addresses independently of the emulator load segment.
CALLS = bytes.fromhex(
    "66bc00020000 66b805000000 66b903000000 "  # 0100 ESP=0200, EAX=5, ECX=3
    "e80b00 a34201 ebfe"                     # 0112 CALL outer, save result at 0142
).ljust(0x20, b"\x90") + bytes.fromhex(
    "e80d00 e2fb 051100 c3"                  # 0120 CALL inner three times, ADD AX,17, RET
).ljust(0x10, b"\x90") + bytes.fromhex(
    "40 ff064001 c3"                         # 0130 INC AX, INC word [0140], RET
).ljust(0x10, b"\x90") + bytes.fromhex("0000 3412") + bytes(0xbc)


def _observe(ip, eax, esp, ecx, memory, *, stack=None):
    steps = [
        {"op": "registers", "as": "cpu"},
        {"op": "assert", "value": "$cpu.project_address", "equals": hex(0x10000 + ip)},
        {"op": "assert", "value": "$cpu.general.eax", "equals": f"0x{eax:08X}"},
        {"op": "assert", "value": "$cpu.general.esp", "equals": f"0x{esp:08X}"},
        {"op": "assert", "value": "$cpu.general.ecx", "equals": f"0x{ecx:08X}"},
        {"op": "memory", "address": "1000:0140", "length": 4, "as": "work"},
        {"op": "assert", "value": "$work.hex", "equals": memory},
    ]
    if stack:
        steps.extend([
            {"op": "memory", "address": f"1000:{esp:04x}", "length": len(stack) // 2, "as": "stack"},
            {"op": "assert", "value": "$stack.hex", "equals": stack},
        ])
    return steps


ENTRY = _observe(0x112, 5, 0x200, 3, "00003412")
OUTER = _observe(0x120, 5, 0x1fe, 3, "00003412", stack="1501")
INNER = _observe(0x130, 5, 0x1fc, 3, "00003412", stack="23011501")
INTERRUPTED = _observe(0x131, 6, 0x1fc, 3, "00003412", stack="23011501")
RETURNED = _observe(0x115, 25, 0x200, 0, "03003412")
STORED = _observe(0x118, 25, 0x200, 0, "03001900")


SETUP = [{"op": "step", "count": 3, "mode": "into"}, *ENTRY]
OVER = {"op": "step", "mode": "over", "count": 1, "timeout_ms": 5000}
INTO = {"op": "step", "mode": "into"}
PROFILES = (("dosbox", False), ("rust-dos", False), ("rust-dos", True))

pytestmark = pytest.mark.skipif(
    not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
    reason="requires prepared DOSBox-X and stock Rust-DOS",
)


def _project(tmp_path, routes):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "CALLS.COM"
    binary.write_bytes(CALLS)
    db = tmp_path / "steps.fdb"
    saved = {}
    with Project.create(db, binary, image="com") as p:
        p.analyze()
        for name, steps in routes.items():
            script = {"format": "fdisbull-script-1", "steps": steps}
            saved[name] = p.debug_save_script(name + ".json", script)
    return db, game, saved


def _launch(project, game, backend, real):
    rust = backend == "rust-dos"
    binary = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
    return project.debugger(binary, game, backend=backend, deterministic=rust, real_mode=real)


def _play(d, saved, *, success=True):
    report = d.script(script_id=saved["script_id"], timeout_ms=30000)
    assert report["script_sha256"] == saved["sha256"]
    assert report["ok"] is success, report["error"]
    if success:
        assert report["completed_steps"] == report["requested_steps"]
        assert all(row["result"]["completed"] for row in report["steps"] if row["op"] == "step")
    return report["steps"]


def test_saved_step_over_equals_nested_into_path(tmp_path):
    # From 0112 the reference executes CALL + 3*(CALL, INC, INC, RET,
    # LOOP) + ADD + RET = 18 into steps. Only the next step may write 0142.
    reference = [
        INTO, *OUTER, INTO, *INNER, INTO, *INTERRUPTED,
        {"op": "repeat", "count": 15, "steps": [INTO]},
    ]
    tail = [*RETURNED, INTO, *STORED]
    db, game, saved = _project(tmp_path, {
        "into": [*SETUP, *reference, *tail],
        "over": [*SETUP, OVER, *tail],
    })
    endpoints = []
    for backend, real in PROFILES:
        for name in ("into", "over"):
            with Project(db) as project, _launch(project, game, backend, real) as d:
                rows = _play(d, saved[name])
                regs = [r["result"] for r in rows if r["op"] == "registers"][-2:]
                words = [r["result"]["hex"] for r in rows if r["op"] == "memory"][-2:]
                endpoints.append([(r["project_address"], r["general"]["eax"], r["general"]["esp"],
                                   r["general"]["ecx"], w) for r, w in zip(regs, words, strict=True)])
    assert all(pair == endpoints[0] for pair in endpoints[1:])


def test_saved_step_over_stops_inside_nested_call(tmp_path):
    # The first INC AX has executed but INC [0140] has not. Both active
    # frames must remain on the stack. Never resume to finish the CALL.
    db, game, saved = _project(tmp_path, {
        "interrupt": [
            *SETUP, {"op": "breakpoint", "address": "1000:0131"}, OVER,
            {"op": "assert", "value": "unreachable", "equals": "unreachable"},
        ],
        "inspect": INTERRUPTED,
    })
    for backend, real in PROFILES:
        with Project(db) as project, _launch(project, game, backend, real) as d:
            rows = _play(d, saved["interrupt"], success=False)
            assert [r["op"] for r in rows[-2:]] == ["breakpoint", "step"]
            assert rows[-2]["ok"] and not rows[-1]["ok"]
            assert rows[-1]["result"]["completed"] is False
            assert not d.closed
            _play(d, saved["inspect"])
