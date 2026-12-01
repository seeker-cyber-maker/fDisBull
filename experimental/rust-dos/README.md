# Rust-DOS probe (experimental)

Status: test-only probe. This is not a backend, not a default change and not
a replacement claim. DOSBox-X remains the default until a separate review
accepts a replacement.

## Purpose

Rust-DOS ships a local HTTP/WebSocket debug server with status, text-screen,
input, screenshot and execution-control endpoints. The probe measures whether
that surface is enough for fDisBull's bounded DOS automation before anyone
invests in a full session adapter.

## What it proves

`src/fdisbull/rust_dos_probe.py` starts an explicitly supplied Rust-DOS
binary with `--hidden --mute --no-config --debug-server 127.0.0.1:0`, parses
the announced loopback port, and exposes:

- status and readiness;
- text-mode screen reads;
- typed DOS commands through `/api/input/type`;
- PNG screenshots through `/api/screenshot`;
- clean shutdown through `/api/control/quit`.

`tests/test_rust_dos_probe.py` has pure parsing/validation checks and one
real-binary test that boots a fixture directory, runs `PROBE.BAT`, observes
`RUSTDOS_PROBE_OK`, captures a screenshot and verifies the process exits.

## Run

```sh
cargo build --release --bin rust-dos   # in a Rust-DOS checkout
RUST_DOS_BIN=/path/to/rust-dos/target/release/rust-dos \
  python3 -m pytest tests/test_rust_dos_probe.py -q
```

The real-binary test skips when `RUST_DOS_BIN` is unset; a set value must
point to an executable. The pure checks always run.

## Observed receipt

`docs/evidence/rust-dos-probe-2026-12-01.json` records a macOS arm64 run
against Rust-DOS 1.9.4 at commit `645869c`:

- 3 tests passed in 1.86 s;
- debug server ready in 0.093 s;
- typed command delivered in 0.633 s;
- full probe completed in 1.515 s;
- 16,156-byte 640x400 text-mode RGBA PNG screenshot; screen showed
  `C:\>PROBE.BAT`, `RUSTDOS_PROBE_OK`.

## Not tested

- graphics-mode screenshots and the documented `/api/screen/text` 409 path;
- mouse input, save states, execution control and breakpoints;
- real games, timing fidelity, sound or windowed takeover;
- any fDisBull `DebugSession`/backend wiring.

## Next step

Map the probe operations onto fDisBull's existing session contract, then
compare semantics and failure modes against DOSBox-X before proposing a
backend. The upstream emulator is GPL-2.0-or-later; this tree vendors no
Rust-DOS source or binary.
