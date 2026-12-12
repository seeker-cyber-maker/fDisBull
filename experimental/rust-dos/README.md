# Rust-DOS probe (experimental)

This experiment uses the local Rust-DOS debug server to evaluate text-mode
DOS automation. The Python probe ships in the fDisBull package and requires
an explicitly supplied Rust-DOS executable. DOSBox-X remains the default
backend. The upstream emulator is GPL-2.0-or-later and is distributed
separately.

## Running the experiment

Build the upstream binary with `cargo build --release --bin rust-dos` in
a Rust-DOS checkout. In the fDisBull checkout, run the probe tests with
the path to that executable.

```sh
RUST_DOS_BIN=/path/to/rust-dos/target/release/rust-dos \
  python3 -m pytest tests/test_rust_dos_probe.py -q
```

The native test creates a fixture directory and starts Rust-DOS with
`--hidden --mute --no-config --debug-server 127.0.0.1:0`. It waits for
the DOS prompt, types `PROBE.BAT`, reads the resulting marker and checks
the dimensions of the text-mode PNG. The probe's `set_fast_forward`
method drives `POST /api/control/fast_forward` when the supplied binary
has that debug-server feature. Shutdown succeeds when the debug server
acknowledges `/api/control/quit` and the emulator exits with code zero.
Early exit, forced cleanup and a missing acknowledgement fail the test.

With `RUST_DOS_BIN` unset, pytest runs the parser, validation and local
HTTP fixture checks and skips the native test. The fixture exercises
direct loopback communication, deadlines, redirects and shutdown failures.

## Core fDisBull session backend

`RustDOSSession` in `src/fdisbull/rust_dos_backend.py` now starts a
project target at its DOS entry point through the probe's `program_start`
stop and exposes a bounded session surface: status, registers, memory,
resume/run, pause, step, screen text, keyboard typing, screenshot and
acknowledged shutdown. Select it with
`debug --backend rust-dos`; DOSBox-X remains the default.

The adapter is deliberately smaller than the DOSBox-X `DebugSession`.
rust-dos 1.10.0 has no debug-server fast-forward or controlled window. It
does expose execution breakpoints, write watchpoints, keyboard and mouse
input, an instruction trace and machine-state files; the adapter exposes
those bounded operations while reporting `full_debug_session: false`.
State save/load is rust-dos machine state only: it does not restore mounted
game files, so `disk_restore` is false in its metadata. A requested
`fast_forward` run advances at normal speed and reports
`fast_forward_effective: false`. The native test starts a looping COM at
entry, sets and removes breakpoints/watchpoints, queues keyboard and mouse
input, captures a state, and verifies the session before shutdown.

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
