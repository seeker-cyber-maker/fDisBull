"""Private fresh E1M1 PS/2 witness. Select only the native node with --require-qemu-games.

Use a private external pytest base and FDISBULL_TARGET_STORE. No state restore,
audio export, source mutation, gameplay writes or legacy backend.
"""
import os
import shutil
import sys
from pathlib import Path

import pytest

from fdisbull.dos_process_image import _root_present
from fdisbull.project import Project
from fdisbull.qemm_runtime import _FATVolume
from fdisbull.qemu_clock import clock_timer_allows_continuation
from support.doom_gameplay import (
    capture_statusbar, decode_ammo_from_wad, digest, runtime_inputs, stage_game, statusbar_delta,
)
from support.doom_le_qemu import PINS
from support.dos_process_fixture import write_image_files
from support.qemu_dos_mouse_fixture import CTMOUSE_SHA256
from test_doom_qemu_pistol_guest_exit_native import _assert_dispatched_chord, _public_exit


# docs/evidence/qemu-sb16-checkpoint-2026-11-16/verification.json
SETTINGS = {
    b"use_mouse": 1, b"mouseb_fire": 0, b"snd_musicdevice": 0, b"snd_sfxdevice": 3,
    b"snd_sbport": 544, b"snd_sbirq": 7, b"snd_sbdma": 1,
}
ARGS = r"-warp 1 1 -skill 2 -nomonsters -nomusic -config D:\MOUSE.CFG"
BOOT = "552f7cbb0625960c050a3e682a4d2121cc2ffdfa9dc9d592ccd49edf179333dc"


def _workspace_startup(prefix):
    """The launcher puts the supplied FAT12 bytes on C: and the game on D:."""
    if b"\x00" in prefix or b"\x1a" in prefix:
        raise ValueError("Cannot append mouse startup past a DOS terminator")
    return prefix + b"\r\nSET BLASTER=A220 I7 D1 H5 T6\r\nC:\\CTMOUSE.EXE /P\r\n"


def _mouse_template(rt, root, driver):
    # A floppy-only launch uses A:. Here the boot drive changes when the
    # launcher builds a disk with two partitions from the original template.
    source, path = rt["boot"], root / "mouse.img"
    initial = _FATVolume(source.read_bytes())
    assert not _root_present(initial, "CTMOUSE.EXE")
    prefix = initial.read("\\FDAUTO.BAT", maximum=65536)
    batch = _workspace_startup(prefix)
    with source.open("rb") as original, path.open("xb") as copy:
        shutil.copyfileobj(original, copy)
    write_image_files(path, root / "driver-files", rt["mcopy"],
                      {"CTMOUSE.EXE": driver.read_bytes(), "FDAUTO.BAT": batch})
    prepared = _FATVolume(path.read_bytes())
    for name in ("CONFIG.SYS", "FDCONFIG.SYS"):
        assert _root_present(prepared, name) == _root_present(initial, name)
        if _root_present(initial, name):
            assert prepared.read("\\" + name, maximum=65536) == initial.read("\\" + name, maximum=65536)
    assert prepared.read("\\FDAUTO.BAT", maximum=65536) == batch
    assert prepared.read("\\CTMOUSE.EXE", maximum=65536) == driver.read_bytes()
    assert digest(source) == BOOT
    return dict(image=path, prepared_sha256=digest(path))


def _mouse_cfg(original):
    """Leave unrelated defaults alone. Supply one numeric entry per selected key."""
    lines = []
    for line in original.rstrip(b"\x1a\r\n").splitlines():
        if b"\x00" in line or b"\x1a" in line:
            raise ValueError("Unexpected embedded DOS configuration terminator")
        fields = line.split(None, 1)
        if not fields or fields[0].lower() not in SETTINGS:
            lines.append(line)
    lines.extend(key + b"\t\t" + str(value).encode("ascii") for key, value in SETTINGS.items())
    return b"\r\n".join(lines) + b"\r\n"


def _advance(debug, ms):
    stop = debug.clock_advance(ms * 1_000_000, timeout_ms=60000)
    assert clock_timer_allows_continuation(stop), "Unexpected or interrupted guest interval"
    budget = stop["clock_budget"]
    assert budget["elapsed_ns"] >= budget["requested_delta_ns"] == ms * 1_000_000
    return stop


def _neutral(debug):
    state = debug.input_state()
    assert state["valid"] and state["pending_edges"] == 0 and not state["leases"]
    assert not (state.get("schedule") or {}).get("requires_resolution")


def _window(debug, *, fire):
    """Identical requested budgets. QMP acceptance is not an exact guest hold time."""
    _neutral(debug)
    elapsed = []
    lease = None
    for down, ms in ((True, 125), (False, 575)):
        if fire:
            if down:
                edge = debug.mouse_button_down("left")
                lease = edge["lease"]
            else:
                assert lease is not None
                edge = debug.mouse_button_up(lease)
            assert edge["lease"] == lease and edge["button"] == "left" and edge["delivery"] == "python_pending"
            assert edge["pending_edges"] == 1
        stop = _advance(debug, ms)
        elapsed.append(stop["clock_budget"]["elapsed_ns"])
        if fire:
            receipt = stop["input_delivery"]
            assert receipt["delivery"] == "qmp_accepted" and receipt["edge_count"] == 1
            assert receipt["sequences"] == [edge["sequence"]] and receipt["guest_consumed"] is None
            if down:
                state = debug.input_state()
                assert state["valid"] and state["pending_edges"] == 0
                assert len(state["leases"]) == 1
                assert state["leases"][lease] == dict(
                    device="mouse", button="left", make="qmp_accepted", release=None)
        else:
            assert "input_delivery" not in stop
            _neutral(debug)
    _neutral(debug)
    return elapsed


def _quit(debug):
    # Same public quit path as test_doom_qemu_pistol_guest_exit_native.
    _neutral(debug)
    assert debug.keyboard_press("f10", hold_ms=120, gap_ms=60)["state"] == "armed"
    _advance(debug, 500)
    prompt = debug.input_schedule_observe()
    _assert_dispatched_chord(prompt)
    _neutral(debug)
    assert debug.keyboard_press("y", hold_ms=120, gap_ms=60)["state"] == "armed"
    for _ in range(40):
        stop = debug.clock_advance(250_000_000, timeout_ms=15000)
        observed = debug.input_schedule_observe()
        if stop["outcome"] == "guest_exit":
            _assert_dispatched_chord(observed)
            _public_exit(debug, stop)
            return
        assert clock_timer_allows_continuation(stop), "Unexpected stop during DOS return"
    pytest.fail("No normal DOS guest return in the bounded quit interval")


def test_native_doom_primary_ps2_shot(tmp_path, pytestconfig, record_property):
    if os.environ.get("FDISBULL_REQUIRE_DOOM_QEMU_MOUSE") != "1":
        pytest.skip("Select the private QEMU-only Doom PS/2 profile")
    if not pytestconfig.getoption("--require-qemu-games"):
        pytest.fail("Select this native node only with --require-qemu-games")
    repo = Path(__file__).resolve().parents[1]
    root = tmp_path.resolve(strict=True)
    store = Path(os.environ["FDISBULL_TARGET_STORE"]).expanduser().resolve(strict=True)
    rt = runtime_inputs(paired=False)
    source = rt["source"]
    for directory in (root, store):
        if directory.is_relative_to(repo) or directory.is_relative_to(source):
            pytest.fail("Keep the temporary directory and object store outside the checkout and originals")
    assert rt["boot_sha256"] == BOOT and rt["firmware"] and Path(rt["firmware"]).is_dir()
    tool = Path(os.environ["FDISBULL_QEMU_IMG"]).expanduser().resolve(strict=True)
    driver = Path(os.environ["FDISBULL_CTMOUSE_EXE"]).expanduser().resolve(strict=True)
    assert tool.is_file() and os.access(tool, os.X_OK) and digest(driver) == CTMOUSE_SHA256
    disk = _mouse_template(rt, root, driver)
    game = stage_game(root, source)
    cfg = game / "MOUSE.CFG"
    with cfg.open("xb") as stream:
        stream.write(_mouse_cfg((game / "DEFAULT.CFG").read_bytes()))
    cfg_hash = digest(cfg)
    counts = []
    owners = []
    database = root / "mouse.fdb"
    try:
        with Project.create(database, game / "DOOM.EXE", image="mz") as project:
            with project.debugger(
                str(rt["qemu"]), game, backend="qemu-dos", dos_directory=str(game),
                dos_boot_image=str(disk["image"]), dos_startup_batch="FDAUTO.BAT",
                dos_mcopy=str(rt["mcopy"]), qemu_transport="pipe", qemu_firmware=rt["firmware"],
                qemu_checkpoint_tool=str(tool), qemu_clock="virtual", qemu_audio="sb16",
                qemu_retrace="precise", dos_arguments=ARGS, boot_timeout_ms=35000,
                _on_spawn=owners.append,
            ) as debug:
                run = debug.run_id
                assert debug.dos_process_info()["state"] == "active"
                profile = debug.vm.machine_configuration["audio_profile"]
                assert profile["profile"] == "sb16" and profile["host_playback"] is False

                def hud(label, expected):
                    _neutral(debug)
                    frame = capture_statusbar(project, debug, root, label)
                    decoded = decode_ammo_from_wad(game / "DOOM.WAD", frame["statusbar"])
                    assert decoded["value"] == expected and decoded["wad_sha256"] == PINS["DOOM.WAD"]
                    counts.append(decoded["value"])
                    return frame

                _advance(debug, 40000)
                initial = hud("initial", 50)
                control_ns = _window(debug, fire=False)
                control = hud("control", 50)
                assert statusbar_delta(initial, control) == 0
                shot_ns = _window(debug, fire=True)
                shot = hud("shot", 49)
                changed = statusbar_delta(control, shot)
                assert changed > 0
                release_ns = _window(debug, fire=False)
                hud("released", 49)
                _quit(debug)
        with Project(database) as reopened:
            row, = [r for r in reopened.debug_runs()["runs"] if r["id"] == run]
            assert row["ended"] is not None and row["metadata"]["source_sha256"] == PINS["DOOM.EXE"]
    finally:
        failures = [p.returncode for p in owners if p.poll() != 0]
        if failures:
            error = sys.exc_info()[1]
            if error is None:
                raise AssertionError(f"Unexpected QEMU owner exits: {failures}")
            error.add_note(f"QEMU cleanup also failed: {failures}")
        assert digest(rt["boot"]) == BOOT and digest(driver) == CTMOUSE_SHA256
        assert digest(rt["qemu"]) == rt["binary_sha256"]["qemu"]
        assert digest(disk["image"]) == disk["prepared_sha256"]
        for directory in (source, game):
            assert {name: digest(directory / name) for name in PINS} == PINS

    assert owners and counts == [50, 50, 49, 49]
    for name, value in {
        "qemu_sha256": rt["binary_sha256"]["qemu"], "boot_sha256": BOOT,
        "driver_sha256": CTMOUSE_SHA256, "mouse_boot_sha256": disk["prepared_sha256"],
        "derived_config_sha256": cfg_hash, "source_sha256": PINS["DOOM.EXE"],
        "wad_sha256": PINS["DOOM.WAD"], "original_config_sha256": PINS["DEFAULT.CFG"],
        "lump_sha256": PINS["AUD512.LMP"], "control_ns": ",".join(map(str, control_ns)),
        "shot_ns": ",".join(map(str, shot_ns)), "ammo": ",".join(map(str, counts)),
        "released_ns": ",".join(map(str, release_ns)),
        "changed_ammo_pixels": changed, "neutral_mouse_after_release": True,
        "guest_exit": 0, "owners_reaped": len(owners),
    }.items():
        record_property(name, value)
