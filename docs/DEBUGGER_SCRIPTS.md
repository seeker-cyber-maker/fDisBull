# Reusable debugger routes and Anchor Stones

Version 0.16.0 adds [guest keyboard input](GUEST_KEYBOARD.md) through
`keyboard.press`, `keyboard.type` and `keyboard.state`, plus explicit bounded
`run`/`wait` operations to let the guest consume queued key events.

Version 0.15.0 adds [saved experiments](DEBUGGER_EXPERIMENTS.md), which capture
the route and restore its native checkpoint, layer stack, breakpoints, watches
and hook hit counts before each baseline/layer trial. Ordinary `load-state`
retains the control semantics described below.

This page's segmented addresses, DOS register names and inline serializer describe DOSBox. Version 0.13.0 adds PE64 watches, layers, `write-memory`, `write-registers` and editable whole-QEMU states through the same foreground script interface. PE uses flat main-image addresses, 64-bit GPR/RIP/RFLAGS names, before-access watches and hash-bound native-state sidecars. See [PE64 usage and limits](WINE_DEBUGGER.md#pe64-watches-layers-and-native-states-0130). DOS guest-time/fast-forward and virtual caves/hooks do not carry over.

The 0.11.0 [code-layer API](CODE_LAYERS.md) adds ordered RAM patches, execution-only overlays, temporal code captures, and bounded breakpoint actions. Those operations require the separate layers backend; the published 0.10.0 backend remains available for the original state/script/watchpoint API.

A full native saved state is called an **Anchor Stone**, a reference to TiGa's
Blob to General game. It is an editable machine-state artifact, like a restorable
crash dump, that can be inspected, forked with explicit RAM/register changes and
restored in a compatible debugger session. [Anchor Stones](ANCHOR_STONES.md)
provide a direct return point; delta rewind follows recorded changes.

A route is a bounded JSON script executed by the foreground debugger owner. It can navigate menus, load an in-game save with mouse clicks, set breakpoints, run until a hit, capture evidence, and restore an emulator checkpoint within the same run. No Python, shell commands, expressions, or arbitrary RPC calls execute from a route.

The [TAS analysis harness guide](TAS_ANALYSIS_HARNESS.md) combines these routes
with observed input, checkpoints and captures for agent automation, focused
investigation and regression testing. It separates the working feedback APIs
from proposed exact timed replay and synchronized frame capture.

There are two different saved states:

- An **in-game save** such as `DINOSG.000` is a game-owned file loaded through the game's menu. Its meaning belongs to DinoPark.
- An **emulator checkpoint** stores DOSBox-X's native machine serialization inside the local fDisBull project. It restores CPU, memory, and the devices covered by DOSBox-X's serializer. It is tied to the original project version, exact emulator binary, launch profile, load segment, and game directory. It can be restored in an existing run or after launching another compatible session.

Native state support comes from [DOSBox-X](https://dosbox-x.com/wiki/Home.html). Cross-version, cross-platform, other CPU-core, arbitrary disk-image, and arbitrary-device compatibility is not established. A native state is not a security sandbox or a complete disk snapshot.

## JSON API

The existing `fdisbull serve --project PROJECT` and `fdisbull debug PROJECT --executable DOSBOX --game-dir DIRECTORY` accept:

| Method | Parameters | Result |
| --- | --- | --- |
| `debug-save-script` | `name`, `script`, optional `version` | Immutable script ID and SHA-256, stored with the project version |
| `debug-scripts` | Optional `version` | Saved script identities |
| `debug-script` | `run`, exactly one of `script` or `script_id`, optional `timeout_ms` | Step results and saved execution-report artifact |
| `debug-save-anchor-stone` | `run`, optional `name`, `max_bytes` | Full native Anchor Stone artifact; payload budget where supported |
| `debug-load-anchor-stone` | `run`, `artifact` | Direct restore with CPU identity and restore-history event |
| `debug-anchor-stone-info` | `artifact` | Offline native-component sizes, saved registers, identity, and derivation |
| `debug-fork-state` | `artifact`, `executable`, `game_dir`, optional `name`, `memory`, `registers` | Derived native checkpoint captured in an isolated paused emulator |
| `debug-memory` | `run`, `address`, optional `cs`, `length` | Runtime bytes at a mapped project address |
| `debug-breakpoint` | `run`, `address`, optional `cs`, `access`, `length` | Execution breakpoint or a group of byte-address data watches |

Saved scripts can also be listed with `fdisbull debug-scripts PROJECT`. `fdisbull debug-save-script PROJECT NAME 'JSON'` stores one without launching the emulator. Python callers use `project.debug_save_script`, `project.debug_scripts`, `debug.script`, `debug.save_state`, `debug.load_state`, and `debug.memory`.

Canonical Python save/load names are `debug.save_anchor_stone()` and
`debug.load_anchor_stone()`. Older `debug-save-state`, `debug-load-state`,
`debug-state-info` and Python state names remain compatible; formats are unchanged.

A script uses `format: "fdisbull-script-1"` and a `steps` array. Supported `op` values include `run`, `click`, `screenshot`, `trace`, `breakpoint`, `delete-breakpoint`, `save-anchor-stone`, `load-anchor-stone`, `registers`, `memory`, `status`, `assert`, and `repeat`; legacy `save-state` and `load-state` remain supported. Other fields are the corresponding Python method's keyword arguments. `as` names a result; a string such as `$stone.artifact` substitutes that result field in a later step. List indices also work, for example `$watch.breakpoints.0.breakpoint_id`. References are values, with no expression evaluation or string interpolation.

```json
{
  "format": "fdisbull-script-1",
  "steps": [
    {"op": "save-anchor-stone", "as": "stone"},
    {"op": "repeat", "count": 3, "steps": [
      {"op": "run", "guest_ms": 1000, "timeout_ms": 5000, "fast_forward": true},
      {"op": "load-anchor-stone", "artifact": "$stone.artifact"}
    ]},
    {"op": "registers", "as": "cpu"}
  ]
}
```

`assert` compares `value` with `equals`. A `run` step expects `guest_time` when `guest_ms` is supplied, otherwise `breakpoint`; specify `expect` to require another outcome. An unexpected timeout or an incomplete trace stops the route and saves the failed step report. Each screenshot, trace, checkpoint, script source, and execution report is retained as a separate project artifact. The complete script is structurally validated before the first guest mutation. Execution stops at the first failure; prior actions remain recorded and are not rolled back automatically.

In 0.11.0 a `screenshot` step accepts `grid:true` and `grid_step:32`. Its result retains the native dimensions and mode ID, so the next click can use it directly:

```json
{"format":"fdisbull-script-1","steps":[
  {"op":"screenshot","name":"menu-grid.png","grid":true,"grid_step":32,"as":"menu"},
  {"op":"click","x":160,"y":160,"mode_id":"$menu.metadata.mode_id","hold_ms":150},
  {"op":"run","guest_ms":1500,"fast_forward":true,"timeout_ms":5000}
]}
```

Coordinates above are illustrative; inspect the actual screen before choosing them. The [coordinate-grid documentation](DOSBOX_DEBUGGER.md#optional-screenshot-coordinate-grid-0110) explains original-frame retention, offline generation and display-doubling flags.

For a known DOS layout, add `cell_grid` to `click-frame` and give zero-based
cell coordinates. The default `placement` is `center`. DOSBox-X and Rust-DOS
also accept `"dosbox"` on the [three measured grids](../experimental/rust-dos/README.md#match-the-dos-mouse-coordinates).
Use literal values for the grid and placement. Check the guest after
advancing it, since a mouse driver can use custom ranges.

`click-frame` captures the screen, marks the target and submits a
mode-bound click. Rust-DOS can report held or delivered input.
The annotation uses eight-pixel grid spacing and
32-pixel label spacing by default. Follow it with `run` and an after-frame
in the same script request.

```json
{"format":"fdisbull-script-1","steps":[
  {"op":"click-frame","x":160,"y":160,"grid_step":8,"as":"action"},
  {"op":"run","guest_ms":1500,"fast_forward":true,"timeout_ms":5000},
  {"op":"screenshot","name":"after.png","grid":true,"grid_step":8}
]}
```

The action returns `frame` and `click`; the frame records `coordinate_grid.target` and is explicitly captured before the queued click. Coordinates stay exact and are not snapped or inferred. Choosing a new coordinate from an unknown image still requires agent inspection outside the script. The combined request avoids separate client calls for a point already chosen.

Limits are 1 MiB of script JSON, eight nesting levels, 1,000 expanded steps, and a script dispatch budget of at most 600,000 host milliseconds. Bounded run/trace calls use the remaining budget. An already dispatched native serialization or RPC is governed by its own RPC deadline and is not preempted by the script dispatch budget.

## QEMU timing and interrupted memory rules

A saved `memory-rule-run` step must complete exactly the requested number
of ticks. A rule exhausted on the last requested tick is complete. Early
exhaustion, a changed context or a competing stop keeps the tick journal
and ends the script before a later rule can modify the guest.

For `clock-advance`, `clock-sync-step` and `retrace-wait`, check the
actual execution receipt. A breakpoint, competing event or unresolved
input can coincide with the timer. A plain timing script may still
inspect registers, memory, status and input and make assertions. Resume
or change the guest only with a new request. In composed scene and
history workflows a competing stop fails the timing step itself.
Host-only synchronization with no guest execution creates no such stop.

## Edit a saved machine state and reinject it

`debug-fork-state` is available through JSON, the one-shot CLI, and `project.debug_fork_state`. It launches a separate emulator, restores the source checkpoint, checks **every** expected memory/register value, applies the edits without executing guest instructions, verifies readback, and captures a new native checkpoint. That temporary emulator is closed afterward. A live run in another server is not changed by forking. The original checkpoint remains immutable; the derivative records its parent artifact/hash and before/after edits.

For example, given a checkpoint where a word at a proposed counter address is `03 00`:

```json
{
  "method": "debug-fork-state",
  "params": {
    "project": "/absolute/path/dinopark.fdb",
    "artifact": "PARENT_STATE_ID",
    "executable": "/absolute/path/dosbox-x",
    "game_dir": "/absolute/path/game",
    "name": "counter-experiment.sav",
    "memory": [
      {"address": "0x471a6", "expected_hex": "0300", "data_hex": "0400"}
    ]
  }
}
```

The address and expected value are experimental inputs, not a claim about the game's counter layout. A mismatch refuses the fork. Register edits use a mapping such as `"registers": {"eax": {"expected": "0x1234", "value": "0xbeef"}}`. Supported names are `eax`, `ebx`, `ecx`, `edx`, `esi`, `edi`, `ebp`, `esp`, `eip`, the six segment registers, and `flags`. Values are unsigned integers or explicit `0x` strings; real-mode segment/IP/flags widths are enforced. Memory edits are limited to the mapped original MZ module, do not resize memory, require nonoverlapping ranges, and total at most 65,536 bytes across at most 64 edits. This interface does not edit arbitrary serialized device structures.

Use the returned artifact ID with `debug-load-state` to inject the derivative into an existing compatible run. Inspect its registers and memory while paused, set breakpoints, and trace or resume it. A route can insert it with `{"op":"load-state","artifact":"DERIVED_STATE_ID"}` at any step. `debug-state-info` inspects saved registers, native components, and derivation without launching an emulator.

RAM edits change the machine snapshot, not static project bytes or code versions. Execution breakpoint placement still checks current instruction bytes against static disassembly. An edited code instruction may therefore be refused until a suitable static representation exists; runtime traces retain the actual executed instruction. There is no inferred promotion of runtime edits into the static source.

### Native DOS process forks

Use `--backend qemu-dos` explicitly with a full process checkpoint. The
Python and JSON forms accept the same launch options using underscores.
Supply the original QEMU, game directory, DOS image, firmware, mcopy,
checkpoint tool and clock profile. For a directory-backed save, select
the same `--dos-directory` or `--dos-file-mode checkpointed`. A versioned
workspace can instead take its original `--freedos-runtime` in place of
`--dos-boot-image`. Supply the original `--qemu-disk-read-profile sync-pio`
when the save requires synchronous IDE reads. Do not substitute a raw boot
image for a runtime component.

The following example uses an authored counter whose original static
address is `0x10128`. An actual project's address and current value must
come from that project.

```sh
fdisbull debug-fork-state "$PROJECT" "$PARENT" \
  --backend qemu-dos --executable "$QEMU" --game-dir "$PROGRAMS" \
  --dos-boot-image "$BOOT" --dos-mcopy "$MCOPY" --dos-startup-batch FDAUTO.BAT \
  --qemu-firmware "$FIRMWARE" --qemu-checkpoint-tool "$QEMU_IMG" \
  --qemu-transport pipe --qemu-clock virtual --name child.qcow2 \
  --memory '[{"address":"0x10128","expected_hex":"0700","data_hex":"0800"}]'
```

The current instruction and every selected range must be inside the
verified, fully live conventional-memory module. Each address uses the
original project coordinates. Segment aliases count as overlapping ranges.
The general registers `eax`, `ebx`, `ecx`, `edx`, `esi`, `edi` and `ebp`
accept guarded 32-bit changes and preserve the upper bits of a wider
native register. The stack pointer, instruction pointer, flags and
segment registers are unavailable. The process must be stopped in
unpaged 16-bit real mode. Raw machines, entry-only saves, protected
or task contexts, active layers, breakpoints, hooks and active guest
save tracking are excluded.

The new owner boots to process entry, then restores the parent by ID and
SHA-256. Edits run while the guest stays stopped. Before publication the
host checks the edited bytes, register bank, unchanged program counter,
controls and any virtual clock, closes the new owner and rechecks the
parent. The child archive and its listing share the same `derivation`
record. Failure leaves the original save intact. `--boot-timeout-ms`
defaults to 240000 and bounds the native fork from launch through the
publication checks. Offline inspection and planning precede that budget.
Cleanup or waiting on the project database can delay an error response.

## Breakpoint access modes

`access` defaults to `x`. An execution breakpoint requires an analyzed instruction and verifies its relocated bytes before placement. Data watches do not require analyzed instructions. They accept mapped module data addresses without requiring disassembly or equality with the original bytes.

| Access | Trigger |
| --- | --- |
| `x` | Execution reaches the selected instruction |
| `r` | A guest CPU data read overlaps a watched byte |
| `w` | A guest CPU data write overlaps a watched byte, including same-value writes |
| `rw` | Either data access |

Data watches currently require the normal CPU core in real mode; fDisBull selects that core explicitly. `length` is 1–256 bytes and creates one native breakpoint per byte; delete the returned IDs individually. Stops occur after the CPU instruction completes and before the following instruction. A repeated instruction such as `REP MOVSW` can finish its entire copy before stopping. Overlapping byte watches report one selected overlap; their IDs do not represent independent write operations or queued stops. The stop reason includes the access address, width, direction, and originating instruction address, plus its mapped project address. Current registers are the post-instruction registers. Instruction fetch, debugger inspection, and host-side reads are excluded. This is scoped CPU data-access instrumentation, not complete device/DMA or protected-mode memory tracing.

## Checkpoint boundaries

States are captured only while stopped and after pending mouse releases complete. Each checkpoint includes a hash manifest of mounted regular game files. Restoring requires an exact manifest match; native flagged-file save/restore is disabled for agent state operations. Restore does not roll back save files or other host files. If a route writes an in-game save, preserve and restore those matching game files separately before restoring an older checkpoint.

A failed native restore closes the session because partial deserialization can leave an inconsistent machine. Successful restore verifies CPU registers, clears pending input, records provenance, and invalidates the cached framebuffer. Run enough guest time for a completed frame before taking another screenshot; a stale pre-restore picture is never returned. Debugger breakpoints are session-owned controls and are not imported from the native checkpoint; existing watches remain configured, while a fresh session starts without the old session's breakpoints.

State artifacts can contain game code, data, and filenames. Keep the project database and any exported `.sav` files local. The repository's DinoPark routes include no game or state bytes.

## DinoPark investigation supplied by the user

The supplied report proposes loading STF7, watching the counters at project linear address `0x471a6`, and tracing the writer around `38ff:211f`; it separately proposes observing division and multiplication routines for revenue. The revenue formula remains an investigation hypothesis. The [parking-purchase experiment](PARKING_COMMIT.md) now records the observed writer and OK-versus-tick timing for the available pmm save. The local game copy initially contains eight `DINOSG.000`–`.007` saves; the reported thirteenth STF7 entry is not present there.

`examples/dinopark/routes/load-dialog.json` is a route from a fresh game entry to OLD GAME and a checkpoint of its dialog. Menu coordinates and save ordering are game-specific. Inspect a captured dialog before adding scroll/select clicks for another save collection. Use `debug-memory` and `r/w/rw` watches to observe the proposed counters; actual runtime observations should be saved separately from static annotations.

Register snapshots expose top-level runtime `cs` and `ip` aliases as hex strings, alongside `segments.cs`, `instruction_pointer`, and mapped `project_address`.
