# Original-game checks with only the native backend

Use these opt-in checks for the native portions of the [December 7 decision](DECISION_qemu-parity-gates-2026-12-07.md).
The declared matrix retains its historical paired names. A QEMU-only run
supplies no new result for the DOSBox-X half of a comparison. The retained
DOSBox-X fallback is a separate rehearsal.

The layers group selects `protected-doom-code-native` for the cold protected
capture and independent fixup check. The real-game campaign already includes
`doom-qemu-only`, which checks the HUD with a no-input control and measures
the interval from tick 64 to 128. These replace the sunset references to
`protected-doom-code-paired`, `doom-gameplay-paired` and
`doom-leveltime-paired`. Their definitions and historical results remain
available. Cross-engine save compatibility still needs its own review.

## Inputs

Place temporary databases, guest disks, WAV files and screenshots outside
the project directory. Keep game files and saves private. Select the
caller-owned, hash-matched files listed in `tests/support/doom_le_qemu.py`
through `FDISBULL_DOOM_LE_SOURCE`. The selector checks every file before use.

Use the same patched QEMU throughout, with its firmware, the FreeDOS boot
floppy, mcopy and qemu-img. Set `FDISBULL_QEMU_DOS`,
`FDISBULL_QEMU_DOS_FIRMWARE`, `FDISBULL_QEMU_DOS_BOOT_IMAGE`,
`FDISBULL_QEMU_DOS_MCOPY` and `FDISBULL_QEMU_IMG` to those paths. The native
tests require support for the modes they exercise, including the virtual
clock, SB16/OPL and owned machine recovery. Keep the invocation name of
mcopy when it points to a multicall binary.

Run `python -m pytest -q tests/test_doom_native_inputs.py` to check profile
selection without a guest. For the following commands use the host's VM
launcher when required and a new external test directory. Do not pass
`--require-native` to a QEMU-only command. In this repository that flag
selects the legacy reference.

```sh
unset FDISBULL_DOSBOX
export FDISBULL_REQUIRE_DOOM_QEMU_ONLY=1
export FDISBULL_REQUIRE_DOOM_E1M1_FRESH_CHECKPOINT=1
export FDISBULL_REQUIRE_DOOM_QEMU_PISTOL_EXIT=1
python -m pytest -q -rs -o junit_family=legacy \
  --junitxml="$PRIVATE_DIR/original-game.xml" \
  tests/test_doom_qemu_only_native.py \
  tests/test_doom_e1m1_qemu_checkpoint_fresh_process_native.py \
  tests/test_doom_qemu_pistol_guest_exit_native.py
```

Unsetting an environment variable leaves binaries on PATH.
To verify independence, select a PATH with no DOSBox executable and record
the launched programs. A successful test with an installed reference alone
does not establish that it was unused.

## Physical mouse button

For the separate native button exercise, set the ordinary QEMU-only inputs
above plus `FDISBULL_CTMOUSE_EXE` as described in the
[driver recipe](DOS_DOOM_AUDIO_MOUSE.md). Select only the native node.

```sh
FDISBULL_REQUIRE_DOOM_QEMU_MOUSE=1 python -m pytest -q --require-qemu-games \
  tests/test_doom_qemu_mouse_native.py::test_native_doom_primary_ps2_shot
```

The test creates its own boot derivative and mouse configuration. It keeps
the original startup prefix and both configuration files if present.
The launcher turns the template into drive C and mounts the game on drive D,
so the batch file invokes the driver from C. The test reads
the ammunition digits from the status bar before and after an input-free
control, one left-button press and release, and another input-free interval.
QMP confirms delivery to the machine. The HUD is the separate observation
of the game's response. The requested hold is 125 ms of virtual time.
Sound Blaster effects are enabled and music is off. Audio fidelity,
relative movement, and checkpoint restoration require separate evidence.

## Which observations to compare

| Native test | Independent check | Limit |
| --- | --- | --- |
| HUD and no-input control | Read the digits using the game's WAD. The counter holds at 50 and changes to 49 after physical input. | The bounded HUD test runs with sound and mouse off. |
| Protected code | Compare the original LE record and runtime target. Reopen in another process and repeat offline analysis on both captures. | Captured bytes do not prove execution. |
| Level time | Observe complete audio frames and virtual time at game ticks 64 and 128. | No cross-engine sample or clock equivalence. |
| Timed intervals | Measure BIOS ticks, game progress and native time over 300, 900 and 1800 ms from tick 70 and 1800 ms from tick 65. | An individual measurement is not a performance benchmark. |
| Game-file save and reload | Create a new save, start a separate machine and verify the game loaded those exact bytes. | No conversion between emulator states. |
| Fresh controller and normal return | Restore the paused machine in a fresh interpreter. The separate audio and exit test confirms the guest returned before closing QEMU. | Neither case qualifies arbitrary DOS protected applications. |

## Checkpoint positions and observations

Keep the clock-selected launch and the stop at the next game tick
separate. Source admission advances the guest in two-second windows.
Compare the restored image to `origin-at-save.png`, captured at the
actual checkpoint. The initial HUD image precedes admission and is
unsuitable as the saved frame. Both paths require the frame, 64-byte
stack sample, exposed CPU, native clock and instruction counter at restore.
They compare the requested input and the actual QEMU callback times
for both key edges. The first edge is due after 2 ms. The release deadline
is 300 ms after the first callback. The test checks the clock, session,
run, order and lease for the delivered pair before comparing timing.
Dispatch alone cannot prove that DOS processed the input.

After 700 ms the test compares virtual-clock progress, stopped position,
the rendered counter and the normalized frame. It records CPU and game
tick differences and reads the BIOS counter independently. An exact
comparison requires the same visible CPU fields and both tick counters.
A difference in the full normalized screen fails the elapsed-time check,
even when the status bar is identical.

For a visual difference, inspect `continuation_comparison.pixels`. It
separates the status bar at rows 168 through 199 from the rows above it.
The changed-location digest covers increasing row-major pixel indices
as 16-bit little-endian integers on the normalized 320 by 200 image. Two
different pairs of frames can have the same changed locations.

The game-instruction case also requires matching CPU, stack, source,
instruction bytes and rendered image at the same later pre-increment tick.
Record how far apart the two paths reached it in nanoseconds and counted
instructions. The private `leveltime_landmark_comparison.arrivals`
compares common pre-increment stops by the value of the game's counter,
keeps unmatched prefixes on their original side, and records the CPU,
BIOS and arrival differences. These are observations of the stopped
guest. They do not measure real hardware speed. A successful comparison
at that tick cannot erase a difference observed at the earlier fixed
duration.

Check the `fresh_controller_same_package` property on both cases. A
process that starts with an installed wheel must open the checkpoint in
that installation even when a source tree is nearby. The private
`fresh-process-result.json` retains the two comparisons and both sets
of observations. Keep it with the original run. If an elapsed-time
comparison fails, report the checkpoint tick, both resulting ticks,
frame digests and later comparison separately.

The [earlier polling study](evidence/qemu-doom-bda-poll-2026-11-25/README.md)
started three intervals at game tick 65 and one at tick 70. The native
checks select each starting position. They do not vary the poll cadence
used by the historical DOSBox-X controller.

The BIOS tick counter is an independent observation. Record its delta
and the difference between its nominal duration and the native virtual
clock. The [November window sweep](evidence/qemu-doom-bda-window-2026-11-25/README.md)
observed 18 BIOS ticks in a 900 ms interval. The game clock, BIOS
counter and virtual clock do not provide interchangeable durations.

## Historical game files

The additional `doom-existing-saves-native` set reads two pre-existing
original game saves. Both files have 24,702 bytes. Select the two inputs
by their independent receipts.

| Selector | Provenance |
| --- | --- |
| `FDISBULL_DOOM_REFERENCE_SAVE` | [DOSBox-X save and QEMU workspace readback](evidence/qemu-doom-crossload-sfx-2026-11-25/verification.json) |
| `FDISBULL_DOOM_NATIVE_SAVE` | [QEMU save from the reverse comparison](evidence/qemu-doom-reverse-crossload-sfx-2026-11-25/verification.json) |

```sh
export FDISBULL_REQUIRE_DOOM_QEMU_ONLY=1
export FDISBULL_REQUIRE_DOOM_QEMU_SAVES=1
python -m pytest -q -rs -o junit_family=legacy \
  --junitxml="$PRIVATE_DIR/existing-saves.xml" \
  tests/test_doom_qemu_save_compat_native.py
```

The DOSBox-X-origin case also compares a quiet interval and a physical key
response with a sound sample decoded from the WAD. Each case requires the
selected save file to remain byte-identical. These checks do not load an
emulator snapshot from another backend or start the original producer.
