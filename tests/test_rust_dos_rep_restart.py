"""Compare all DOSBox-X stops, including intermediate string restart boundaries."""
import os

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from test_rust_dos_access import machine as machine


# Establish a private stack. Save AX, call the worker, restore BX and park.
# The worker copies five equal bytes, compares them and changes two words.
MIXED = bytes.fromhex(
    "bcc001 b83412 bb0000 b90000 ba0000 be8001 bf9001 fc 50 e80300 5b ebfe "
    "b90500 f3a4 be8001 bf9001 b90500 f3a6 7501 90 83069001ff 83269001ff "
    "ff069201 8b169201 52 58 c3"
).ljust(0x80, b"\0") + b"HELLO".ljust(16, b"\0") + b"HELLO".ljust(48, b"\0")

# Nine bytes backwards. The repeated scan finds its match on visit six.
REVERSE = bytes.fromhex(
    "b80000 bb0000 ba0000 be8801 bf9801 66b90900cdab fd f3a4 bf9801 b90900 b044 f2ae "
    "fc bf9001 b90900 f3aa ebfe"
).ljust(0x80, b"\0") + b"ABCDEFGHI".ljust(64, b"\0")

PAIRED = pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                            reason="requires RUST_DOS_BIN and FDISBULL_DOSBOX")


def _trial(project, game, mode, end_ip, view="dosbox-rep", *, boundaries=None):
    rust = mode != "dosbox"
    backend = "rust-dos" if rust else "dosbox"
    binary = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
    rows = []
    with project.debugger(binary, game, backend=backend, deterministic=rust, real_mode=mode == "real") as d:
        if rust:
            assert d.registers()["native_cpu_mode"] == mode
        extra = {} if boundaries is None else {"rep_boundaries": boundaries}
        point = d.breakpoint("1000:0180", access="rw", length=64, view=view if rust else "static", **extra)
        if rust:
            assert point["timing_reproduced"] is False
        for _ in range(32):
            result = d.run(timeout_ms=8000)
            assert result["outcome"] == "breakpoint"
            regs = d.registers()
            ip = int(regs["instruction_pointer"], 16)
            values = [int(regs["general"][name], 16) & 0xffff
                      for name in ("eax", "ebx", "ecx", "edx", "esi", "edi", "esp")]
            rows.append((ip, values, d.memory("1000:0180", length=64)["hex"]))
            if rust:
                assert result["breakpoint_id"] == point["breakpoint_id"]
                assert result["timing_reproduced"] is False
                hit = result["stop_reason"]["data_access"]
                if result["rep_restarts"]:
                    restart, = result["rep_restarts"]
                    assert hit["stop_unit"] == "rep_group" and hit["rep_restart"] == restart
                    assert result["stop"]["registers_stage"] == "after-REP-group-and-paused-restart"
                    assert not result["stop"]["native_restart"]
                    assert restart["timing_reproduced"] is False
                    if view == "rep-boundary":
                        assert restart["requested_boundary"] == {
                            "address": hex(0x10000 + ip), "remaining_cx": values[2]}
                        size = restart["original_cx"] - values[2]
                    else:
                        size = 1 if view == "rep-element" else 4
                    assert restart["executed"] == size and restart["native_restart"] is False
                    assert restart["remaining_cx"] == values[2] == restart["original_cx"] - size
                    assert restart["restart_ip"] == ip
                    assert restart["restart_state_seq"] == result["status"]["state_seq"]
            if ip == end_ip:
                return rows
        pytest.fail("Expected the final stop before the bounded run limit")


def _check_reference(reference, grouped, elements, restart_pcs):
    # DOSBox-X can exhaust its CPU slice before the nominal REP limit.
    # Require every observed state, in order, including any shorter groups.
    assert [r for r in reference if r[0] not in restart_pcs] == [
        r for r in grouped if r[0] not in restart_pcs]
    assert len(grouped) <= len(reference) <= len(elements)
    assert restart_pcs <= {ip for ip, _, _ in reference}
    if [(ip, regs[2]) for ip, regs, _ in reference] == [(ip, regs[2]) for ip, regs, _ in grouped]:
        assert reference == grouped
    for sequence in (reference, grouped):
        cursor = 0
        for row in sequence:
            cursor = elements.index(row, cursor) + 1
        assert cursor == len(elements)


@PAIRED
def test_mixed_stop_sequences_including_restarts(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "MIX.COM"
    binary.write_bytes(MIXED)
    with Project.create(tmp_path / "mixed.fdb", binary, image="com") as project:
        project.analyze()
        reference = _trial(project, game, "dosbox", 0x11b)
        grouped = _trial(project, game, "v86", 0x11b)
        assert [ip for ip, _, _ in grouped] == [
            0x117, 0x11d, 0x120, 0x122, 0x12b, 0x12d, 0x135,
            0x13a, 0x13e, 0x142, 0x143, 0x144, 0x11a, 0x11b]
        assert grouped[2][1][2] == grouped[4][1][2] == 1
        assert reference[-1][1][1] == 0x1234 and reference[-1][1][-1] == 0x1c0
        assert _trial(project, game, "real", 0x11b) == grouped
        elements = _trial(project, game, "v86", 0x11b, "rep-element")
        assert len(elements) == 20
        _check_reference(reference, grouped, elements, {0x120, 0x12b})
        # Use only the PC and remaining count of intermediate stops as
        # input. Verify the full observed state, including 64 bytes of RAM.
        cuts = [dict(address=f"1000:{ip:04x}", remaining_cx=regs[2])
                for ip, regs, _ in reference if ip in (0x120, 0x12b)]
        for mode in ("v86", "real"):
            assert _trial(project, game, mode, 0x11b, "rep-boundary", boundaries=cuts) == reference


@PAIRED
def test_paired_descending_copy_early_compare_and_stosb_tail(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "BACKWARD.COM"
    binary.write_bytes(REVERSE)
    with Project.create(tmp_path / "copy.fdb", binary, image="com") as project:
        project.analyze()
        reference = _trial(project, game, "dosbox", 0x12b)
        grouped = _trial(project, game, "v86", 0x12b)
        assert [values[2] for _, values, _ in grouped] == [5, 1, 0, 5, 3, 5, 0]
        assert bytes.fromhex(reference[-1][2])[16:25] == b"D" * 9
        elements = _trial(project, game, "v86", 0x12b, "rep-element")
        assert len(elements) == 24
        _check_reference(reference, grouped, elements, {0x116, 0x120, 0x129})


@pytest.mark.parametrize("machine", [REVERSE], indirect=True)
def test_restart_preserves_ecx_and_can_be_saved_before_resuming(machine):
    d = machine
    point = d.breakpoint("1000:0195", access="w", view="dosbox-rep")
    assert not point["native_restart"] and point["rep_group_size"] == 4
    with pytest.raises(ValueError, match="one instruction access view"):
        d.breakpoint("1000:0180", access="r", view="instruction")
    first = d.run(timeout_ms=5000)
    assert first["stop_reason"]["data_access"]["after_hex"] == b"FGHI".hex()
    assert int(d.registers()["ecx"], 16) == 0xabcd0005
    saved = d.save_state()
    for _ in range(2):
        d.load_state(saved["artifact"])
        d.breakpoint("1000:0190", access="w", view="dosbox-rep")
        result = d.run(timeout_ms=5000)
        assert result["steps"] == 2 and result["rep_restarts"][0]["remaining_cx"] == 1
        assert d.memory("1000:0190", length=9)["hex"] == b"ABCDEFGHI".hex()
        assert int(d.registers()["ecx"], 16) == 0xabcd0000


@pytest.mark.parametrize("machine", [REVERSE], indirect=True)
@pytest.mark.parametrize("failed_call", [1, 2])
def test_lost_rep_register_reply_reaps_temporary_guest(machine, monkeypatch, failed_call):
    d = machine
    d.breakpoint("1000:0190", length=9, access="w", view="dosbox-rep")
    write = d.probe.write_registers
    count = 0

    def lose_reply(*args, **kwargs):
        nonlocal count
        reply = write(*args, **kwargs)
        count += 1
        if count == failed_call:
            raise TimeoutError("lost REP register reply")
        return reply

    monkeypatch.setattr(d.probe, "write_registers", lose_reply)
    with pytest.raises(TimeoutError, match="lost REP register reply"):
        d.run(timeout_ms=5000)
    assert d.closed and d.probe.returncode is not None


@pytest.mark.parametrize("machine", [bytes.fromhex("bf0601 b90800 f3aa ebfe")], indirect=True)
def test_refuses_overwriting_restart_instruction_before_temporary_edits(machine):
    machine.breakpoint("1000:0106", access="rw", view="dosbox-rep")
    with pytest.raises(UnqualifiedBoundary, match="overwrite"):
        machine.run(timeout_ms=5000)
    assert machine.registers()["ip"] == "0106" and machine.registers()["cx"] == "0008"


@pytest.mark.parametrize("machine", [bytes.fromhex(
    "be8001 bf9001 b90900 b044 f2ae b90900 f3ac ebfe"
).ljust(0x80, b"\0") + b"abcdefghi".ljust(16, b"\0") + b"ABCDEFGHI"], indirect=True)
def test_checked_steps_stop_on_fourth_match_and_load_in_groups(machine):
    d = machine
    point = d.breakpoint("1000:0180", length=25, access="r", view="dosbox-rep")
    first = d.step(4)
    assert first["reason"] == "step" and first["completed"] and first["paused"]
    assert first["timing_reproduced"] is False
    result = d.step(12)
    assert not result["completed"] and result["steps"] == 1
    assert result["outcome"] == "breakpoint" and result["breakpoint_id"] == point["breakpoint_id"]
    assert result["rep_restarts"] == []
    assert result["stop_reason"]["data_access"]["repeat_count"] == 4
    assert d.registers()["cx"] == "0005" and d.registers()["ip"].lower() == "010d"
    for index, letter, cx in ((0, "d", 5), (1, "h", 1), (2, "i", 0)):
        step = d.step(2 if index == 0 else 1)
        assert step["completed"] and step["reason"] == "breakpoint"
        assert step["timing_reproduced"] is False
        assert bool(step["rep_restarts"]) == bool(cx)
        regs = d.registers()
        assert int(regs["cx"], 16) == cx and int(regs["ax"], 16) & 255 == ord(letter)


@pytest.mark.parametrize("machine", [REVERSE], indirect=True)
def test_rep_group_rejects_drift_after_temporary_count_limit(machine, monkeypatch):
    d = machine
    d.breakpoint("1000:0190", length=9, access="w", view="dosbox-rep")
    original = d._access_transition

    calls = []

    def corrupt_receipt(before, deadline, *, rep_limit, max_string_bytes=256, view=None):
        assert max_string_bytes == 256  # Partial restarts keep the original operand bound.
        calls.append((view, rep_limit is not None))
        status, items = original(before, deadline, rep_limit=rep_limit, max_string_bytes=max_string_bytes, view=view)
        if rep_limit is None:
            assert view is None  # The inner transition uses the reduced CX without another restart.
            items[0]["before_hex"] = "00" * items[0]["length"]
        return status, items

    monkeypatch.setattr(d, "_access_transition", corrupt_receipt)
    with pytest.raises(UnqualifiedBoundary, match="initial operand prediction"):
        d.run(timeout_ms=5000)
    assert calls[-2:] == [("dosbox-rep", True), (None, False)]
    assert d.closed and d.probe.returncode is not None


@pytest.mark.parametrize("machine", [REVERSE], indirect=True)
def test_count_boundaries_restore_and_do_not_extend_early_compare(machine):
    d = machine
    cuts = [dict(address="1000:0116", remaining_cx=3), dict(address="0x10116", remaining_cx=8),
            dict(address="1000:0120", remaining_cx=1), dict(address="1000:0120", remaining_cx=6)]
    point = d.breakpoint("1000:0180", access="rw", length=64, view="rep-boundary", rep_boundaries=cuts)
    assert not point["native_restart"] and not point["timing_reproduced"]
    point["rep_boundaries"].clear()  # No mutable bindings escape the adapter.
    cuts[0]["remaining_cx"] = 0
    other = d.breakpoint("1000:0116", access="x", view="rep-boundary")
    assert [p["remaining_cx"] for p in other["rep_boundaries"]] == [8, 3, 6, 1]
    assert d.run()["rep_restarts"] == []  # Arrival at the copy before its first element.
    d.delete_breakpoint(other)
    saved = d.save_experiment("cx", script={"format": "fdisbull-script-1", "backend": "rust-dos",
                                           "steps": [{"op": "run", "expect": "breakpoint"}]})
    for trial in range(2):
        if trial:
            binding = d.restore_experiment(saved["artifact"])["controls"]["breakpoints"][point["breakpoint_id"]]
            assert binding["breakpoint_id"] != point["breakpoint_id"]
            assert binding["rep_boundaries"] == other["rep_boundaries"]
        for ip, count, visited, restart in [(0x116, 8, 1, True), (0x116, 3, 5, True), (0x118, 0, 3, False),
                                             (0x120, 6, 3, True), (0x122, 3, 3, False)]:
            stop = d.run(timeout_ms=10000)
            regs = d.registers()
            assert (int(regs["ip"], 16), int(regs["ecx"], 16)) == (ip, 0xabcd0000 + count)
            assert stop["stop_reason"]["data_access"]["repeat_count"] == visited
            assert bool(stop["rep_restarts"]) == restart
            assert stop["native_restart"] is False and stop["timing_reproduced"] is False


@pytest.mark.parametrize("machine", [REVERSE], indirect=True)
def test_unqualified_count_plan_is_refused_before_installation(machine):
    d = machine
    before = d.status()
    def point(**options):
        return d.breakpoint("1000:0180", access="rw", length=64, **options)

    plan = [dict(address="1000:0116", remaining_cx=8)]
    with pytest.raises(ValueError, match="requires"):
        point(view="instruction", rep_boundaries=plan)
    for cuts in (None, [], plan * 129, plan * 2, [{"address": "1000:0116"}],
                 [dict(address="1000:0116", remaining_cx=True)],
                 [dict(address="1000:0116", remaining_cx=0)],
                 [dict(address="1000:0116", remaining_cx=256)],
                 [dict(address="1000:0100", remaining_cx=2)],
                 [dict(address="lin:0x9000", remaining_cx=2)],
                 plan + [dict(address="0x10116", remaining_cx=8)]):
        with pytest.raises(ValueError):
            point(view="rep-boundary", rep_boundaries=cuts)
    assert not d._access_points
    point(view="rep-boundary", rep_boundaries=plan)
    with pytest.raises(ValueError, match="one REP"):
        point(view="rep-boundary", rep_boundaries=[dict(address="1000:0116", remaining_cx=3)])
    assert len(d._access_points) == 1
    after = d.status()
    assert all(before[k] == after[k] for k in ("icount", "state_seq", "stop_seq"))
