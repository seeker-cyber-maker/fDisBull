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
database outside the mount.

```sh
fdisbull import /path/to/game/GAME.COM analysis.fdb --image com
fdisbull analyze analysis.fdb --start 1000:0100 --max-instructions 12
fdisbull debug analysis.fdb --backend rust-dos \
  --executable /path/to/rust-dos --game-dir /path/to/game
```

Read the first JSON line and replace `RUN` below with `result.run`. Send
one request per line. This example advances up to 100 ms of guest time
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

## Debugging and limits

- For an analyzed COM instruction at the default entry, pass
  `"address":"1000:0100"` or `"address":"0x10100"` to `debug-breakpoint`.
  Both are project addresses. The adapter maps the address into the loaded
  program and checks the instruction bytes, accounting for MZ relocations.
  For an explicit guest address use an object such as
  `{"space":"segmented","segment":"1234","offset":"0100"}`. This bypasses
  static byte verification. Write watches detect changed values of 1, 2
  or 4 bytes. A write of the same value can go unnoticed.
- Use `debug-run` and `debug-wait` with bounded guest time and a host
  timeout. The clock comes from the emulator. Stock 1.10.0 runs at normal
  speed and reports `fast_forward_effective: false` even when acceleration
  is requested. There is no controlled window, full rewind or hook support.
- Paused 16-bit real-mode and V86 sessions support transient edits.
  `debug-write-memory` requires `address`, `data_hex` and matching
  `expected_hex` for conventional memory from 0x500 through 0x9FFFF.
  For `debug-write-registers`, pass e.g.
  `"registers":{"ax":{"expected":"0000","value":"1234"}}`.
  Only AX, BX, CX, DX, SI and DI are editable. Both operations check the
  paused state sequence, read back changes and leave the static version intact.
- Release held keys before `debug-save-state`. Load a compatible artifact
  with `debug-load-state` using the same project version, executable,
  runtime profile and game directory. Restore resets breakpoints, watches
  and key leases. The adapter re-arms DOS exit tracking. Reinstall your
  own stops. Mounted files are outside the checkpoint (`disk_restore: false`).

## Run the checks

```sh
RUST_DOS_BIN=/path/to/rust-dos python3 -m pytest -q tests/test_rust_dos*.py
```

Without `RUST_DOS_BIN` the native cases skip. Local HTTP fixtures cover
protocol, deadlines and failure handling. Native tests exercise the
foreground JSON-lines CLI, COM and relocated MZ breakpoints, guest input,
write watches, edits, trace bounds, restore, a VGA mode 13h color frame,
and all three turns and scoring of the repository's CC0 Five Dice fixture.
The color test checks a few pixels of an exported PNG. Timing, audio and
general graphics fidelity still need separate validation.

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
