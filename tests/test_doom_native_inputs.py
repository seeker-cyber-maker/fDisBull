"""The original-game QEMU profile must be selectable before installing a reference emulator."""
from hashlib import sha256
from pathlib import Path
import sys

import pytest

from support import doom_gameplay as game
from test_doom_e1m1_qemu_checkpoint_fresh_process_native import _runtime


@pytest.fixture
def inputs(tmp_path, monkeypatch):
    # Only exercise host-side selection. No emulator or game is started.
    exe = Path(sys.executable).resolve()
    floppy = tmp_path / "boot.img"
    floppy.write_bytes(b"synthetic selection fixture")
    game_dir = tmp_path / "game"
    game_dir.mkdir()
    contents = {name: b"synthetic " + name.encode() for name in game.PINS}
    for name, data in contents.items():
        (game_dir / name).write_bytes(data)
    monkeypatch.setattr(game, "PINS", {name: sha256(data).hexdigest() for name, data in contents.items()})
    mcopy = tmp_path / "mcopy"
    mcopy.symlink_to(exe)
    for key, value in {
        "FDISBULL_DOOM_LE_SOURCE": game_dir,
        "FDISBULL_QEMU_DOS": exe,
        "FDISBULL_QEMU_DOS_BOOT_IMAGE": floppy,
        "FDISBULL_QEMU_DOS_MCOPY": mcopy,
        "FDISBULL_QEMU_IMG": exe,
        "FDISBULL_QEMU_DOS_FIRMWARE": tmp_path,
        "FDISBULL_REQUIRE_DOOM_E1M1_FRESH_CHECKPOINT": "1",
    }.items():
        monkeypatch.setenv(key, str(value))
    monkeypatch.delenv("FDISBULL_DOSBOX", raising=False)
    return exe, game_dir, mcopy


@pytest.mark.parametrize("drift", [
    "cpu", "stack", "landmark", "origin_only", "cold_only",
    "virtual_ns", "instruction_count", "bios_ticks_equal", "cpu_equal",
])
def test_sync_pio_requires_every_shared_arrival_and_both_execution_states(drift):
    from test_doom_e1m1_qemu_checkpoint_fresh_process_native import _require_exact_pio
    comparison = dict(exact_continuation=True, stack_equal=True)
    row = dict(virtual_ns=0, instruction_count=0, bios_ticks_equal=True, cpu_equal=True)
    arrivals = dict(origin_only=[], cold_only=[], common=[row, dict(row)])
    landmark = dict(exact_state_match=True, arrivals=arrivals)
    _require_exact_pio(comparison, landmark)
    if drift == "cpu":
        comparison["exact_continuation"] = False
    elif drift == "stack":
        comparison["stack_equal"] = False
    elif drift == "landmark":
        landmark["exact_state_match"] = False
    elif drift in ("origin_only", "cold_only"):
        arrivals[drift] = [1]
    else:
        # Change only an earlier arrival while keeping the final stop exact.
        row[drift] = False if drift.endswith("_equal") else 1
    with pytest.raises(AssertionError):
        _require_exact_pio(comparison, landmark)


def test_checkpoint_selection_is_independent_of_reference(inputs, monkeypatch):
    exe, source, mcopy = inputs
    native = _runtime()
    assert native["source"] == source.resolve()
    assert native["mcopy"] == mcopy and native["checkpoint_tool"] == exe
    assert native["binary_sha256"] == {"qemu": game.digest(exe)}
    assert "dosbox" not in native
    with pytest.raises(RuntimeError, match="FDISBULL_DOSBOX"):
        game.runtime_inputs()
    monkeypatch.setenv("FDISBULL_DOSBOX", str(source / "absent"))
    assert _runtime() == native
    monkeypatch.setenv("FDISBULL_DOSBOX", str(exe))
    both = game.runtime_inputs()
    assert both["dosbox"] == exe and both["binary_sha256"]["dosbox"] == game.digest(exe)


@pytest.mark.parametrize("name", list(game.PINS))
def test_native_selection_still_requires_each_original_input(inputs, name):
    (inputs[1] / name).write_bytes(b"changed")
    with pytest.raises(ValueError, match="input mismatch"):
        _runtime()


@pytest.mark.parametrize("key", [x for x in game.ENV_NAMES if x != "FDISBULL_DOSBOX"])
def test_native_selection_requires_its_own_inputs(inputs, monkeypatch, key):
    monkeypatch.delenv(key)
    with pytest.raises(RuntimeError, match=key):
        _runtime()


def test_historical_save_selectors_match_the_archived_receipts(monkeypatch, tmp_path):
    import json
    from test_doom_qemu_save_compat_native import SAVES, _selected

    root = Path(__file__).resolve().parents[1] / "docs" / "evidence"
    legacy = json.loads((root / "qemu-doom-crossload-sfx-2026-11-25/verification.json").read_text())
    old = json.loads((root / "qemu-doom-reverse-crossload-sfx-2026-11-25/verification.json").read_text())
    entry = legacy["scope"]["save_interchange"]
    assert entry["producer"] == "DOSBox-X" and entry["bytes"] == 24702
    assert SAVES["FDISBULL_DOOM_REFERENCE_SAVE"] == entry["save_sha256"] == entry["workspace_readback_sha256"]
    assert old["scope"]["save"]["producer"] == "QEMU DOS"
    assert SAVES["FDISBULL_DOOM_NATIVE_SAVE"] == old["scope"]["save"]["sha256"]
    for key in SAVES:
        monkeypatch.delenv(key, raising=False)
        with pytest.raises(ValueError, match="Missing private"):
            _selected(key)
        path = tmp_path / key
        monkeypatch.setenv(key, str(path))
        path.write_bytes(bytes(24703))
        with pytest.raises(ValueError, match="24702-byte"):
            _selected(key)
        path.write_bytes(bytes(24702))
        with pytest.raises(ValueError, match="recorded digest"):
            _selected(key)


def test_mouse_startup_keeps_the_prefix_and_uses_the_composite_boot_drive():
    from test_doom_qemu_mouse_native import _workspace_startup

    prefix = b"@ECHO OFF\r\nSET KEEP=1\r\n"
    result = _workspace_startup(prefix)
    assert result.startswith(prefix)
    assert result[len(prefix):].splitlines() == [
        b"", b"SET BLASTER=A220 I7 D1 H5 T6", b"C:\\CTMOUSE.EXE /P"
    ]
    for marker in (b"\x00", b"\x1a"):
        with pytest.raises(ValueError, match="terminator"):
            _workspace_startup(prefix + marker)


def test_mouse_cfg_preserves_other_defaults_and_selects_primary_button():
    from test_doom_qemu_mouse_native import SETTINGS, _mouse_cfg

    raw = b"screenblocks 10\r\nuse_mouse 0\r\nUSE_MOUSE 0\r\nsnd_musicdevice 3\r\n\x1a"
    result = _mouse_cfg(raw)
    assert result.startswith(b"screenblocks 10\r\n") and _mouse_cfg(result) == result
    assert [line.split() for line in result.splitlines()[1:]] == [
        [key, str(value).encode()] for key, value in SETTINGS.items()
    ]
    assert SETTINGS[b"use_mouse"] == 1 and SETTINGS[b"mouseb_fire"] == 0
    assert SETTINGS[b"snd_musicdevice"] == 0 and SETTINGS[b"snd_sfxdevice"] == 3
    with pytest.raises(ValueError):
        _mouse_cfg(b"screenblocks 10\x1ause_mouse 0")


def test_native_original_game_selections_never_require_the_reference_emulator():
    import json

    root = Path(__file__).resolve().parents[1]
    plan = json.loads((root / "docs/DOS_QEMU_PARITY_WORK.json").read_text())

    def selectors(name):
        item = plan["environment_profiles"][name]
        result = set(item.get("inputs", [])) | set(item.get("require", {}))
        for parent in item.get("extends", []):
            result.update(selectors(parent))
        return result

    for key, switch in (
        ("doom-qemu-only", "FDISBULL_REQUIRE_DOOM_QEMU_ONLY"),
        ("doom-mouse-button-native", "FDISBULL_REQUIRE_DOOM_QEMU_MOUSE"),
        ("doom-existing-saves-native", "FDISBULL_REQUIRE_DOOM_QEMU_SAVES"),
        ("doom-fresh-process-checkpoint-native", "FDISBULL_REQUIRE_DOOM_E1M1_FRESH_CHECKPOINT"),
        ("doom-leveltime-checkpoint-native", "FDISBULL_REQUIRE_DOOM_E1M1_FRESH_CHECKPOINT"),
        ("doom-qemu-pistol-guest-exit-native", "FDISBULL_REQUIRE_DOOM_QEMU_PISTOL_EXIT"),
    ):
        spec = plan["test_sets"][key]
        required = selectors(spec["environment_profile"])
        assert switch in required
        assert {"FDISBULL_QEMU_DOS", "FDISBULL_QEMU_DOS_BOOT_IMAGE", "FDISBULL_QEMU_DOS_MCOPY",
                "FDISBULL_QEMU_DOS_FIRMWARE", "FDISBULL_QEMU_IMG", "FDISBULL_DOOM_LE_SOURCE"} <= required
        assert not any("DOSBOX" in name for name in required)
        assert "--require-native" not in spec["argv"]  # This repository flag requires DOSBox-X.
        if key == "doom-mouse-button-native":
            assert "FDISBULL_CTMOUSE_EXE" in required and "--require-qemu-games" in spec["argv"]
        if key == "doom-existing-saves-native":
            assert {"FDISBULL_DOOM_REFERENCE_SAVE", "FDISBULL_DOOM_NATIVE_SAVE",
                    "FDISBULL_REQUIRE_DOOM_QEMU_ONLY"} <= required
    for key in ("doom-gameplay-paired", "doom-leveltime-paired", "protected-doom-code-paired"):
        assert "FDISBULL_DOSBOX" in selectors(plan["test_sets"][key]["environment_profile"])


def _armed_and_dispatched():
    # Build independent plan and callback observations. The release deadline
    # is relative to the actual first callback, not its planned deadline.
    from copy import deepcopy
    start = 40_000_000_000
    stop = start + 700_000_000
    clock = dict(clock_domain="QEMU_CLOCK_VIRTUAL", epoch="one", start_ns=start)
    steps = [dict(key="ctrl", sequence=i+1, lease="hold", down=i == 0, delay_ns=d,
                  deadline_ns=start+d if i == 0 else None, dispatch_ns=None, lateness_ns=None)
             for i, d in enumerate((2_000_000, 300_000_000))]
    arm = dict(**clock, run="run", session_id="input", token="press", sequences=[1, 2],
               edge_count=2, deadline_ns=steps[0]["deadline_ns"], state="armed",
               press=dict(steps=steps, modifiers=[], hold_ms=300, key="ctrl"))
    event = deepcopy(arm)
    event.update(state="dispatched", requires_resolution=False, observed_ns=stop,
                 reason="dispatch-complete", guest_consumed=None, device_queue_accepted=None)
    event["press"].update(dispatched_count=2, undispatched_count=0)
    first, release = event["press"]["steps"]
    first.update(dispatch_ns=first["deadline_ns"]+64, lateness_ns=64)
    due = first["dispatch_ns"] + release["delay_ns"]
    release.update(dispatch_ns=due, deadline_ns=due, lateness_ns=0)
    event.update(terminal_ns=due, dispatch_ns=due)
    return arm, dict(input_delivery=event, clock_budget=dict(clock, stopped_ns=stop))


def test_game_dispatch_preserves_both_actual_callback_times():
    from test_doom_e1m1_qemu_checkpoint_fresh_process_native import _key_dispatch
    arm, advance = _armed_and_dispatched()
    down, up = _key_dispatch(arm, advance)
    assert down["lateness_ns"] == 64 and up["lateness_ns"] == 0
    assert up["deadline_ns"] == down["dispatch_ns"] + 300_000_000
    assert arm["press"]["steps"][1]["deadline_ns"] is None


@pytest.mark.parametrize("change", [
    "epoch", "terminal", "reordered", "callback", "deadline", "lease", "token", "late",
    "unresolved", "unknown", "prefix", "sequence", "duration", "observed",
])
def test_game_dispatch_refuses_an_unrelated_or_incomplete_callback(change):
    from test_doom_e1m1_qemu_checkpoint_fresh_process_native import _key_dispatch
    arm, advance = _armed_and_dispatched()
    delivered = advance["input_delivery"]
    steps = delivered["press"]["steps"]
    if change == "epoch":
        advance["clock_budget"]["epoch"] = "two"
    elif change == "terminal":
        delivered["terminal_ns"] -= 1
    elif change == "reordered":
        steps.reverse()
    elif change == "callback":
        steps[1]["dispatch_ns"] = None
    elif change == "deadline":
        steps[1]["deadline_ns"] -= 64
    elif change == "lease":
        steps[1]["lease"] = "other"
    elif change == "token":
        delivered["token"] = "other"
    elif change == "late":
        steps[0]["lateness_ns"] = 0
    elif change == "unresolved":
        delivered["requires_resolution"] = True
    elif change == "unknown":
        delivered["state"] = "delivery_unknown"
    elif change == "prefix":
        delivered["press"]["dispatched_count"] = 1
    elif change == "sequence":
        delivered["sequences"] = [1, 3]
    elif change == "duration":
        steps[1]["delay_ns"] -= 1
    elif change == "observed":
        delivered["observed_ns"] -= 1
    with pytest.raises(AssertionError):
        _key_dispatch(arm, advance)


def test_game_frame_delta_identifies_equal_sized_changes_in_different_places(tmp_path):
    from PIL import Image
    from test_doom_e1m1_qemu_checkpoint_fresh_process_native import _frame_difference
    a, b = tmp_path / "a.png", tmp_path / "b.png"
    frame = Image.new("RGB", (320, 200))
    frame.save(a)
    assert _frame_difference(a, a)["pixels"] == 0
    frame.putpixel((319, 167), (1, 2, 3))
    frame.save(b)
    one = _frame_difference(a, b)
    assert one["pixels"] == one["scene_pixels"] == 1 and one["hud_pixels"] == 0
    frame.putpixel((319, 167), (0, 0, 0))
    frame.putpixel((0, 168), (1, 2, 3))
    frame.resize((640, 400), Image.Resampling.NEAREST).save(b)
    two = _frame_difference(a, b)
    assert two["pixels"] == two["hud_pixels"] == 1 and two["scene_pixels"] == 0
    assert one["changed_index_sha256"] != two["changed_index_sha256"]


def _arrivals():
    return [dict(tick=n, virtual_ns=n * 128, instruction_count=n, bios_ticks=7, cpu_sha256=str(n))
            for n in range(18, 23)]


def test_later_game_stops_match_by_counter_value_with_independent_cpu_and_clock():
    from test_doom_e1m1_qemu_checkpoint_fresh_process_native import _align_arrivals
    origin, cold = _arrivals()[2:], _arrivals()
    cold[3].update(virtual_ns=21*128-128, instruction_count=21-1, bios_ticks=8, cpu_sha256="different")
    cold[2].update(virtual_ns=19*128+64, instruction_count=19)
    cold[1].update(instruction_count=18)
    cold[0].update(instruction_count=17)
    view = _align_arrivals(origin, cold, 20, 18, 22)
    assert view["origin_only"] == [] and view["cold_only"] == [18, 19]
    assert [row["tick"] for row in view["common"]] == [20, 21, 22]
    assert view["common"][1] == dict(tick=21, virtual_ns=-128, instruction_count=-1,
                                      cpu_equal=False, bios_ticks_equal=False)
    assert view["common"][-1]["cpu_equal"] and view["common"][-1]["virtual_ns"] == 0


@pytest.mark.parametrize("bad", ["missing", "duplicate", "cpu-count", "clock", "wrong-start"])
def test_later_game_stops_preserve_gaps_and_order(bad):
    from test_doom_e1m1_qemu_checkpoint_fresh_process_native import _align_arrivals
    cold = _arrivals()
    if bad == "missing":
        del cold[1]
    elif bad == "duplicate":
        cold[2]["tick"] -= 1
    elif bad == "clock":
        cold[1]["virtual_ns"] = cold[0]["virtual_ns"]
    elif bad == "cpu-count":
        cold[1]["instruction_count"] = 0
    elif bad == "wrong-start":
        cold[0]["tick"] += 3
    with pytest.raises(AssertionError):
        _align_arrivals(_arrivals(), cold, 18, 18, 22)
