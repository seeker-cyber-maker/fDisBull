# Rust-DOS debugger (experimental)

Use `debug --backend rust-dos` with a separately installed Rust-DOS
executable. DOSBox-X remains the default. The adapter starts one hidden,
muted process with a loopback debug server and stops at the DOS program's
entry point. This path has been exercised with stock Rust-DOS 1.10.0 on
macOS arm64. The upstream emulator is GPL-2.0-or-later and distributed
separately.

## Start a session

Use a private, writable copy of the program directory. The original COM
or MZ executable must be directly inside it and match the imported file's
SHA-256. The emulator can change files in that directory. Keep the project
database outside the mount. Changing SQLite files can otherwise invalidate
a restore. To inspect dependency paths without starting an emulator, run
`fdisbull capabilities --rust-dos /path/to/rust-dos`. Look for
`debug.rust-dos`. Executable detection leaves runtime validation pending.

```sh
fdisbull import /path/to/game/GAME.COM analysis.fdb --image com
fdisbull analyze analysis.fdb --start 1000:0100 --max-instructions 12
fdisbull debug analysis.fdb --backend rust-dos \
  --executable /path/to/rust-dos --game-dir /path/to/game
```

Read the first JSON line and replace `RUN` below with `result.run`. Send
one request per line. This example requests 100 ms of guest time
unless a stop arrives first, then captures the screen and shuts down.

```jsonl
{"id":1,"method":"debug-registers","params":{"run":"RUN"}}
{"id":2,"method":"debug-run","params":{"run":"RUN","guest_ms":100,"timeout_ms":3000}}
{"id":3,"method":"debug-screen-text","params":{"run":"RUN"}}
{"id":4,"method":"debug-screenshot","params":{"run":"RUN","name":"frame.png"}}
{"id":5,"method":"debug-stop","params":{"run":"RUN"}}
```

For graphics use the PNG. The text view reads the text-mode screen.
The project retains the run, events and artifacts after the process exits.
Use `debug-stop` even after a DOS `guest_exit` to reap the emulator.

## Choose a clock

By default the adapter polls the guest clock and pauses on reaching the
requested duration. Polling can overshoot. Add `--deterministic` to the
debug command, set `deterministic: true` on `debug-launch`, or call
`project.debugger(executable, game_dir, backend="rust-dos", deterministic=True)`
to use native timed stops. The profile fixes the startup clock at
1995-04-11 12:34:56, cycles per millisecond at 10,000 and input ticks at
10 ms. The adapter checks these timing settings at startup.

In this mode a run with `guest_ms` targets the current whole guest
millisecond plus the request. A fractional start can shorten the elapsed
interval. Inspect `guest_elapsed_ms` and the signed `guest_boundary_delta_ns`.
Breakpoints, watches and program exits can stop execution earlier. A host
timeout can interrupt a run at a different point on each attempt.
`program_exit` can return control to a DOS parent. After `guest_exit`
you can still inspect the final screen or restore a live checkpoint.

## Repeat a route

Before the first run of the COM example, use `debug-script` to check the
entry address and capture the text in one request. The route and its
result become project artifacts.

```jsonl
{"id":6,"method":"debug-script","params":{"run":"RUN","timeout_ms":3000,"script":{"format":"fdisbull-script-1","backend":"rust-dos","steps":[{"op":"registers","as":"entry"},{"op":"assert","value":"$entry.project_address","equals":"0x10100"},{"op":"screen-text"}]}}}
```

To reuse a script after reopening a project, store its `script` object
with `debug-save-script` and pass the returned `script_id` to
`debug-script`. For a run expected to return to the DOS shell, use
`{"op":"run","expect":"guest_exit","timeout_ms":3000}`. A failed
script that sent keyboard input closes the emulator to avoid leaving
keys held. See the [saved script test](../../tests/test_rust_dos_script.py)
for an end-to-end example.

## Observe input and frames

`debug-frame-probe` accepts up to 4,096 screenshot pixel coordinates on a
paused guest. The adapter checks the native RGB24 frame dimensions, length
and state sequence. Here is a probe for the [drawing test](../../tests/test_rust_dos_workspace.py).

```jsonl
{"id":7,"method":"debug-frame-probe","params":{"run":"RUN","points":[[74,40],[75,41]]}}
```

Pass the returned numeric `mode_id` and `frame_id` with `x` and `y` to
`debug-click` to reject a stale target. `debug-click-frame` saves a labeled
image of the chosen point before submitting the click. For a drag, use
`debug-mouse-down`, `debug-mouse-move` and `debug-mouse-up` with the original
button lease. The [scene test](../../tests/test_rust_dos_video.py) combines
pixel and RAM observations with a named action and a checked outcome.

A deterministic input can return `held: true` while queued. Pass its numeric
`op` as `operation` to `debug-input-result` after advancing the guest.
The live session tracks up to 4,096 recent operations. Verify the program's
response separately with a pixel, register or memory observation. Release
owned keys before typing text. A press cannot release a leased modifier.

## Debugging and limits

- For an analyzed COM instruction at the default entry, pass
  `"address":"1000:0100"` or `"address":"0x10100"` to `debug-breakpoint`.
  Both are project addresses. The adapter maps the address into the loaded
  program and checks the instruction bytes, accounting for MZ relocations.
  For an explicit guest address use an object such as
  `{"space":"segmented","segment":"1234","offset":"0100"}`. This bypasses
  static byte verification. Address fields supplied as strings are hexadecimal.
  JSON integers keep their numeric value. At launch, `verified_entry_bytes`
  records how many entry bytes matched the relocated image (up to 16,
  zero for an entry outside the file-backed module). Write watches detect changed values of 1, 2
  or 4 bytes. A write of the same value can go unnoticed.
- Use `debug-run` and `debug-wait` with bounded guest time and a host
  timeout. The clock comes from the emulator. Stock 1.10.0 runs at normal
  speed and reports `fast_forward_effective: false` even when acceleration
  is requested. Controlled windows and native hooks are unavailable.
- Paused 16-bit real-mode and V86 sessions support transient edits.
  `debug-write-memory` requires `address`, `data_hex` and matching
  `expected_hex` for conventional memory from 0x500 through 0x9FFFF.
  For `debug-write-registers`, pass e.g.
  `"registers":{"ax":{"expected":"0000","value":"1234"}}`.
  Only AX, BX, CX, DX, SI and DI are editable. Both operations check the
  paused state sequence, read back changes and leave the static version intact.
- `debug-trace` records up to 10,000 instruction fetches. Use
  `event-trace-query` or `event-search-start` on the trace artifact after
  reopening the project. A verified site needs a qualified address and
  matching relocated instruction bytes. Modified or unmapped bytes cannot
  establish a static site. An observed next fetch can show a branch target
  or fallthrough. Instruction completion remains unknown.
- To [search live RAM](../../tests/test_rust_dos_search.py), pass a linear
  range and explicit `task_id` to `debug-memory-snapshot` on an unpaged
  guest in conventional RAM. Use `memory-search-start`, take another
  snapshot, then `memory-search-refine` and `memory-search-results`.
  A selected candidate can supply a one-shot edit plan or a finite rule.
  `debug-memory-rule-tick` checks it once at a stop. In deterministic mode,
  `debug-memory-rule-run` starts immediately, rounds subsequent intervals
  up to meet the requested duration and checks the elapsed guest time
  before each new tick. An intervening exit or other stop ends the run.

## Checkpoints and branches

Release held keys and buttons and drain pending input before
`debug-save-anchor-stone` or `debug-save-state`. Use `debug-load-anchor-stone`
or `debug-load-state` with the same project version, executable, runtime
profile and game directory. Restore clears breakpoints, watches, input
leases, outstanding operation IDs and previous RAM capture identities.
The adapter re-arms DOS exit tracking. Reinstall other stops.

Rust-DOS checks recorded mounted files during restore. A changed, missing
or added regular file can invalidate a checkpoint. Older unchecked saves
are refused. Native file enumeration can omit unreadable entries and
symlinked directories. Keep a separate copy of writable data. Machine
restore leaves all mounted files in place (`disk_restore: false`).

`debug-state-info` checks the stored hash and reads the native v1 slot
header offline. Only a live restore verifies compatibility.
`debug-fork-state` inherits the parent's timing profile, checks all expected
values and overlapping RAM ranges in an isolated stopped session, then
saves a derived checkpoint with its parent hash and verified edit receipts.
See the [fork test](../../tests/test_rust_dos_forks.py) for an example
changing AX and two bytes while preserving the parent.

## Stop at an instruction or return to an earlier one

For a short search, `debug-trace-until` compares the current stopped
instruction before advancing. This example looks for the next `jmp` within
16 checked steps. Set `max_steps` to zero to test only the current stop.

```jsonl
{"id":8,"method":"debug-trace-until","params":{"run":"RUN","until":{"kind":"mnemonic","equals":"jmp"},"max_steps":16,"timeout_ms":5000}}
```

Require `matched` and `exact_stop` before acting. The adapter declines
input actions during the search and refuses armed breakpoints or watches.
The stored `trace-until` artifact describes observed stops. Use a separate
`debug-trace` for offline fetch searches.

For [live rewind](../../tests/test_rust_dos_rewind.py), release input and
pause on an instruction in the original DOS module. Start a fresh history
with `debug-rewind-start`. Pass `count` to `debug-rewind-record` to save a
checkpoint before each native step. Then `debug-rewind` with `count` restores
an earlier checkpoint and checks registers, clock, code bytes and instruction
count. Inspect the remaining step and byte budgets with `debug-rewind-status`.
The default is 16 captures and 64 MiB. Branches keep old artifacts and their
cost. An unrelated mutation or session close invalidates the live cursor.

Both operations require verified original instruction bytes and unpaged
16-bit real or V86 execution. Each step checks the observed CPU fetch.
Instructions outside that range, including transitions into system code,
can end a search or invalidate a recording. The [saved route test](../../tests/test_rust_dos_script.py)
combines recording, rewind and a new search starting at the restored PC.

## Run the checks

```sh
RUST_DOS_BIN=/path/to/rust-dos FDISBULL_DOSBOX=/path/to/dosbox-layers \
  python3 -m pytest -q tests/test_rust_dos*.py
```

Without `RUST_DOS_BIN` the native cases skip. The optional comparison
requires both executables. Local HTTP fixtures cover protocol, deadlines
and failure handling. Native tests include three repository games.

| Program | Observed behavior |
| --- | --- |
| [Five Dice](../../tests/test_rust_dos_five_dice.py) | Three turns, score checked against dice, normal exit |
| [Tic-Tac-Toe](../../tests/test_rust_dos_game_route.py) | Reopened saved script, occupied square refused, 1–0 win repeated after restore |
| [Snake](../../tests/test_rust_dos_snake.py) | Growth, turn, wall collision, reset and exit in an MZ game |

The [two-backend test](../../tests/test_rust_dos_comparison.py) runs the
same 27 script steps on DOSBox and deterministic Rust-DOS and compares
six board snapshots and the final score record. That comparison covers
only this route. Timing, audio and general graphics fidelity still need
separate validation.

## Historical observation

The [December 1 receipt](../../docs/evidence/rust-dos-probe-2026-12-01.json)
records a macOS arm64 run of Rust-DOS 1.9.4 at commit `645869c`.
After the server announced its port, readiness took 0.093 s. The probe
observed `RUSTDOS_PROBE_OK` 0.633 s after it began typing `PROBE.BAT`.
It captured a 16,156-byte, 640 × 400 RGBA PNG. The full run took 1.515 s.

That run recorded neither the quit acknowledgement nor the exit code,
so graceful shutdown requires a fresh native run with the current check.
The fixture measured text-mode input and output. Graphics-mode fidelity,
disk-restoring state, game timing, sound, windowed takeover and full
DOSBox-X parity remain separate qualification work.
