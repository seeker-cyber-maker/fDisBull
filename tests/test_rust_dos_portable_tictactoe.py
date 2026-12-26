"""One saved ATTT.COM route with rejection traces and three round endings."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil

import pytest

from fdisbull.project import Project


SOURCE = Path(__file__).parents[1] / "fixtures/freeware-games/tic-tac-toe/original/learner/ATTT.COM"
IDENTITY = "b582a31d28d9a265c38d29ed09dffe0396f47e6bf4497569766c036f6674fc43"
KEYS = ("qweasdzxc", "789456123")
LINES = ("012", "345", "678", "036", "147", "258", "048", "246")


def _move(board, player, key):
    # The learner README specifies key ownership and the no-overwrite rule.
    keys = KEYS[player - 1]
    if key not in keys or board[keys.index(key)] != " ":
        return board, player, 0
    index = keys.index(key)
    mark = "xo"[player - 1]
    board = board[:index] + mark + board[index + 1:]
    if any(all(board[int(i)] == mark for i in line) for line in LINES):
        return board, player, player
    return board, 3 - player, 0 if " " in board else 3


def _game():
    steps = []
    wait = {"op": "run", "guest_ms": 250, "timeout_ms": 5000}

    def observe(board, player, winner=0, starter=1):
        # Skip four transient character-drawing bytes. Track all nine board
        # cells and the six adjacent turn, outcome and score fields instead.
        fields = bytes([player, winner, starter, int(winner == 1), int(winner == 2), 9 - board.count(" ")])
        steps.extend([
            {"op": "memory", "address": "1000:0103", "length": 9, "as": "board"},
            {"op": "assert", "value": "$board.hex", "equals": board.encode().hex()},
            {"op": "memory", "address": "1000:0110", "length": 6, "as": "stats"},
            {"op": "assert", "value": "$stats.hex", "equals": fields.hex()},
        ])

    def play(key, state, *, ret=None, starter=1):
        board, player, winner = state
        assert winner == 0
        after = _move(board, player, key)
        if ret is not None:
            # The learner's input parser begins immediately after the DOS
            # character read. Stop before RET, independently of wall timing.
            steps.append({"op": "breakpoint", "address": "1000:02aa", "as": "parser"})
        steps.append({"op": "keyboard.press", "key": key})
        if ret is not None:
            steps.extend([
                {"op": "run", "timeout_ms": 6000, "expect": "breakpoint"},
                {"op": "delete-breakpoint", "breakpoint_id": "$parser.breakpoint_id"},
                {"op": "trace", "count": 2, "view": "before-last", "as": "pair"},
                {"op": "assert", "value": "$pair.metadata.trace_window.pending_project_address",
                 "equals": "0x102ac"},
                {"op": "trace-until", "until": {"kind": "mnemonic", "equals": "ret"},
                 "max_steps": 30, "timeout_ms": 10000, "as": "path"},
                {"op": "assert", "value": "$path.matched_event.site.address", "equals": 0x10000 + ret},
            ])
        steps.append(wait)
        observe(*after, starter=starter)
        return after

    steps.append(wait)
    state = (" " * 9, 1, 0)
    observe(*state)
    # First X move, occupied corner, wrong player's key, legal O move.
    for key, ret in [("q", 0x427), ("7", 0x432), ("e", 0x39d), ("5", 0x431), ("w", None)]:
        state = play(key, state, ret=ret)
    assert state == ("xx  o    ", 2, 0)
    steps.append({"op": "save-anchor-stone", "as": "fork"})
    for outcome, continuation in [(1, "1e"), (2, "9c1"), (3, "9z4d2c")]:
        if outcome != 1:
            steps.append({"op": "load-anchor-stone", "artifact": "$fork.artifact"})
            observe(*state)
        branch = state
        for key in continuation:
            branch = play(key, branch)
        assert branch[2] == outcome
    # Acknowledging the draw starts the second round with O on an empty board.
    steps.extend([{"op": "keyboard.press", "key": "r"}, wait])
    state = (" " * 9, 2, 0)
    observe(*state, starter=2)
    play("5", state, starter=2)
    steps.extend([
        {"op": "keyboard.press", "key": "esc"},
        {"op": "run", "timeout_ms": 6000, "expect": "guest_exit", "as": "exit"},
        {"op": "assert", "value": "$exit.stop.exit_code", "equals": 0},
    ])
    return {"format": "fdisbull-script-1", "steps": steps}


# Exact parser control flow for this pinned NASM variant. Offset 02AC is
# the jump following CMP AL,1B. Each path ends before the pending RET.
_COMMON = [0x2ac, 0x2b0, 0x2b5]
_RETURNS = [
    _COMMON + [0x2b9, 0x2bb, 0x2e0, 0x2e5, 0x2e9, 0x2ee, 0x41e, 0x423, 0x427],
    _COMMON + [0x379, 0x37b, 0x39e, 0x3a3, 0x432],
    _COMMON + list(range(0x379, 0x39e, 2)),
    _COMMON + list(range(0x379, 0x38c, 2)) + [0x3d8, 0x3dd, 0x3df, 0x3e4, 0x428, 0x42d, 0x431],
]


def _readback(project, report, directory):
    def document(artifact):
        out = directory / (artifact + ".json")
        project.debug_export(artifact, out)
        return json.loads(out.read_bytes())

    # Only reopened artifacts are used for comparing traces and game state.
    stored = document(report["artifact"])
    assert stored["run"] == report["run"] and stored["ok"]
    assert stored["script_sha256"] == report["script_sha256"]
    assert stored["completed_steps"] == stored["requested_steps"]

    def results(op):
        return [step["result"] for step in stored["steps"] if step["op"] == op]

    for trace, path in zip(results("trace-until"), _RETURNS, strict=True):
        data = document(trace["trace_artifact"])
        assert data["collector"]["exact_stop"] and data["window"]["reason"] == "predicate"
        assert data["collector"]["steps"] == len(path) - 1
        assert [event["project_address"] for event in data["events"]] == [hex(0x10000 + ip) for ip in path]
        pending = data["events"][-1]
        assert pending["execution_bytes"].lower().startswith("c3")
        assert pending["observation"]["instruction_completed"] is False
    stone, = results("save-anchor-stone")
    assert project.debug_anchor_stone_info(stone["artifact"])["sha256"] == stone["sha256"]
    assert len(results("load-anchor-stone")) == 2
    memory = [bytes.fromhex(row["hex"]) for row in results("memory")]
    states = list(zip(memory[::2], memory[1::2], strict=True))
    assert len(states) == 21
    assert states[1] == states[2] == states[3]
    assert states[5] == states[8] == states[12] == (b"xx  o    ", bytes.fromhex("020001000003"))
    assert states[7] == (b"xxx o o  ", bytes.fromhex("010101010005"))
    assert states[11] == (b"xxo o o x", bytes.fromhex("020201000106"))
    assert states[18] == (b"xxoooxxox", bytes.fromhex("020301000009"))
    return states, stone["artifact"]


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires prepared DOSBox-X and stock Rust-DOS")
def test_saved_tictactoe_branches(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    path = shutil.copyfile(SOURCE, game / SOURCE.name)
    assert sha256(path.read_bytes()).hexdigest() == IDENTITY
    database = tmp_path / "game.fdb"
    with Project.create(database, path, image="com") as project:
        project.analyze()
        saved = project.debug_save_script("branches.json", _game())
    readings = []
    for backend, real in (("dosbox", False), ("rust-dos", False), ("rust-dos", True)):
        rust = backend == "rust-dos"
        exe = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
        with Project(database) as project:
            with project.debugger(exe, game, backend=backend, deterministic=rust, real_mode=real) as d:
                report = d.script(script_id=saved["script_id"], timeout_ms=90000)
                assert report["ok"], (backend, real, report["error"])
                assert report["script_sha256"] == saved["sha256"]
        with Project(database) as reopened:
            readings_for_run, stone = _readback(reopened, report, tmp_path)
            readings.append(readings_for_run)
            # Native saves remain local to the backend and CPU profile.
            with reopened.debugger(exe, game, backend=backend, deterministic=rust, real_mode=real) as fresh:
                fresh.load_anchor_stone(stone)
                assert fresh.memory("1000:0103", length=9)["hex"] == b"xx  o    ".hex()
                assert fresh.memory("1000:0110", length=6)["hex"] == "020001000003"
    assert readings[0] == readings[1] == readings[2]
    assert sha256(path.read_bytes()).hexdigest() == IDENTITY
