# Rust-DOS debugger (experimental)

Use `debug --backend rust-dos` with a separately installed Rust-DOS
executable. DOSBox-X remains the default. The adapter starts a hidden,
muted process with a loopback debug server and stops at the DOS program's
entry point. This path has been exercised with stock Rust-DOS 1.10.0 and 1.10.1 on
macOS arm64. The upstream emulator is GPL-2.0-or-later and distributed
separately.

On Linux, the hidden Rust-DOS process still initializes SDL video. On
a host without an X display or a Wayland session the adapter requests
SDL's `dummy` video driver for that child only. Check the run metadata
or the Z ready event's `debugger` object for `requested_sdl_video_driver`.
This path supports software VGA.
It does not provide an OpenGL display or a window for the optional
viewer. Desktop sessions keep automatic driver selection. The adapter
continues to exclude inherited SDL settings from the child.

The stock path is the default throughout this guide. An explicit local
fork can opt into [native debugger extensions](NATIVE.md). Read the
runtime feature list before choosing range, overlay, REP or timing
semantics. The emulator and its installation remain separate.

## Check the local installation

Run the built-in doctor with a fresh output directory. Its disposable MZ
program checks a data read, a seeded same-value write, a split value-change
watch, a paused execute substitution and a deterministic fast-forward
request. Inspect `pacing` for observed guest batches or the fallback reason.
The [installed doctor](../../tests/test_rust_dos_doctor.py) also steps
over the program's INT 10h video setup and restores the entry state.
Its `video_step` records the continuation and counter delta. After an
independent run, `mode13h` records the cleared video memory digest
and two corner samples from the same pause as the saved frame.
The doctor restores the entry state before the original breakpoint, trace,
edit, restore and mouse checks. It exports a receipt, trace and two PNGs.

```sh
fdisbull doctor --backend rust-dos --executable /path/to/rust-dos --output ./rust-dos-check
```

## Start a session

Use a private, writable copy of the program directory. The original COM
or MZ executable must be directly inside it and match the imported file's
SHA-256. The emulator can change files in that directory. Keep the project
database outside the mount. Changing SQLite files can otherwise invalidate
a restore.

During long traces the adapter can reuse one idle HTTP/1.1 connection
per emulator. A pause request can use a separate connection while
another reply is pending. The [transport checks](../../tests/test_rust_dos_keepalive.py)
cover stale sockets, incomplete replies, deadlines and shutdown. The
client replaces a known closed socket before dispatch. If a reply goes
missing after a step, edit or input request, delivery can be uncertain.
The transport does not automatically send the request again.

To inspect dependency paths without starting an emulator, run
`fdisbull capabilities --rust-dos /path/to/rust-dos`. Look for
`debug.rust-dos`. Executable detection leaves runtime validation pending.

Both shells can interpret filenames such as `EXIT.COM` as internal
commands. The launchers use [backend-specific command lists](../../tests/test_rust_dos_launch.py)
and create a temporary byte-identical DOS name when necessary. A name
collision stops launch. The imported filename and source hash stay fixed.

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

Add `--dot-mode` (alias `--window`) to display a watch-only copy of the
paused RGB image at launch and after debugger operations. The hidden
emulator still owns the session. A separate local Tk process receives image
bytes over a pipe and cannot send guest input. It requires Tk and a local
macOS or X11 display. Inspect `viewer` and `viewer_error` on `debug-status`.
The viewer checks its mapped image against the guest frame hash. This
does not imply a continuous video stream or confirm that a person saw it.

## Keep a Z controller open

Use an existing project and a trusted Python action file. A file
containing just `ACTIONS = {}` enables the built-in operations.

```sh
fdisbull z-controller analysis.fdb --backend rust-dos \
  --executable /path/to/rust-dos --game-dir ./game \
  --actions ./actions.py --root ./work --deterministic
```

For real mode, add `--real-mode`. On a compatible fork, add
`--native-extensions` to require negotiated controls. All three switches
require `--backend rust-dos`. The default launch remains unchanged.
Inspect `ready.debugger` for the run ID, executable digest, runtime
profile and negotiated features. Send one JSON object per line.

```jsonl
{"verb":"list"}
{"verb":"run","params":{"guest_ms":250,"fast_forward":false}}
{"verb":"frame","params":{"output":"evidence/first.png"}}
{"verb":"close"}
```

The interval is illustrative. Check the reported stop, elapsed guest
time and `fast_forward_effective`. A timed stop can precede a redraw.
`list` shows `unavailable_builtins` and dependent `unavailable_actions`
for the selected session. Existing recipes stay
on disk. The controller checks named recipe dependencies and the current
queue before dispatch. It rechecks queued work before claiming it.
Earlier steps can change the queue. A trusted Python handler can use
high-level session methods such
as `ctx.d.keyboard_press("a")` and `ctx.d.frame_probe(...)`. Review
Python handlers separately. The controller cannot predict their effects.
See [the controller tests](../../tests/test_z_rust_dos.py).

### Read a Rust-DOS diagnostic

Send `{"verb":"list"}` and inspect `builtin_parameters.call.methods`.
Stock and extended Rust-DOS sessions expose five read-only methods.
A smaller adapter can offer the original three. Use the session's live
list for discovery. `agent.capabilities` copies the Rust-DOS capability
map established at launch. It describes the entire backend.
`input.keyboard.state` reads the owned leases and shared input queue.
The pending count can include mouse input.
The DOSBox-X raw request interface remains specific to DOSBox-X.

```jsonl
{"verb":"call","params":{"method":"session.status"}}
{"verb":"call","params":{"method":"state.get_registers","params":{}}}
{"verb":"call","params":{"method":"agent.capabilities"}}
{"verb":"call","params":{"method":"input.keyboard.state"}}
```

For `memory.read`, supply the verified guest range in `params.params`.
The `address` object takes `space` (`linear` or `physical`) and `offset`
(unsigned 32-bit integer or `0x` hex string). Alongside `address`, supply
`length` of 1–4096 bytes and optionally `view` set to `ram`. Wrapping ranges
are rejected. Normal pause and mapping checks apply. Each method returns
the full native reply. Check stop identity before combining observations.
This interface cannot write memory, resume the guest or dispatch arbitrary
debugger requests.

### Observe or invoke a guest near call

Opt into [native debugger extensions](NATIVE.md) on a compatible fork.
Check each verb's `requires.feature` in the `list` result under
`builtin_parameters` for `near_frame_v1`. Use only recovered guest sites
in flat, unpaged 32-bit protected mode. Verify the active CS against
`code_selector`, the original bytes and the exact paused instruction.

| Verb | When to use it |
| --- | --- |
| `invoke-native` | Supply a qualified `entry`, safe caller `boundary`, `code_selector` and original `expected_hex` signature. |
| `capture-native-call` | Observe one original E8 call at `callsite` under a chosen `name`. Omit `trigger` if already stopped there. `execute:false` records inputs only. |
| `native-capture-watch` | Use `op` set to `arm` with 1–16 known `callsites`, `name` and `code_selector`. Use `status` to inspect, `finish` at an owned hit or `cancel` to remove owned points. |
| `invoke-captured-call` | Replay a completed observation by `name` in the same live instance. Recheck caller segments, call bytes and callee signature. |

Watch arming and replay can advance the guest during qualification.
Set `qualification_guest_ms` to zero to require the current pause.
Watch status and cancellation never resume the guest. Preserve foreign
stops. Before replay require `status="returned"` and true values for
`return_address_matches`, `returned_stack_matches` and
`returned_segments_match`. Check any subsequent redraw separately.
Each owner retains at most the 32 most recent caller marks. Loading a
checkpoint invalidates the marks. After load, eviction or a new launch,
capture again. Saved JSON records cannot recreate a live frame.

Successful invocation restores borrowed CPU and stack state while
retaining the callee's game and file effects. On failure inspect the
phase, current stop and any cleanup errors manually. Never assume
restoration succeeded. No operation retries the call automatically.

### Inspect save data at one pause

Both `serializer-discovery` and `serializer-candidates` work at an
idle program pause on stock and extended Rust-DOS, with either clock.
Use `list` to check the session and the accepted arguments. Supply
absolute half-open `linear32` ranges from the loaded program. These
inspectors interpret the selected bytes as x86-32 data, even at a
16-bit CPU stop. Establish that interpretation separately.

Start with `serializer-discovery` and filenames from one identified
save. Review its `anchors`, `callers` and `serializer_targets`. Use
`serializer-candidates` only with explicit caller ranges and a known
register ABI. Check `issues` and unresolved fields in the full report
at the returned `path`. A filename or length match alone cannot
establish which data a program actually saved.

Every read belongs to one stopped session. Reads use the same state
sequence, separately check the stop sequence and stay within qualified
guest RAM. Paging requires an observed mapping and agreement between
linear and physical bytes. Unavailable spans can leave unresolved
candidates. A changed pause, failed transport or inconsistent reply
invalidates the inspection before it replaces any retained result.
The read budget is at most 60 seconds and respects a shorter enclosing
deadline. Neither operation resumes the guest or invokes a routine.

The [save layout comparison](../../tests/test_z_save_exchange.py)
reads two file records from an inert table at program entry. The
[offline tests](../../tests/test_z_rust_dos_saves.py) cover changed
sessions, split reads, paged memory and queued work.

### Observe ordinary or deterministic register stops

At a fresh Rust-DOS `program_start`, check `list`, then send
`{"verb":"sample-contexts","params":{"probes":3,"guest_ms":2}}`.
Require `status=sampled` and inspect `completed_probes`. Each row in
`observations` records `guest_ns`, `stop_seq`, `cpu_mode`, `cs`, `ip`,
`flags` and `esp` from that stop. One entry and three completed
intervals give four rows. By default only the register observations
are returned. `selector_candidates` groups nonzero code selectors by
first observation in protected mode with the VM flag clear. Check
`observation_indices`, `observed_ips` and `qualified=false`. A group
identifies a register value only. It establishes no descriptor base,
role or executable mapping. Real and virtual 8086 rows produce no
candidate. A failed Rust-DOS series with errors returns no groups.

For a bounded memory observation, send
`{"verb":"sample-contexts","params":{"probes":2,"guest_ms":2,"linear_bytes":16}}`.
The optional `linear_bytes` integer accepts 0 through 64. Zero
disables the extra reads. The controller uses the numeric IP or
protected-mode EIP as a possible linear address. It does not add the
CS base. The bytes cannot identify what the CPU executed.

Check `linear_ip_probe.status` on each row. An `observed_bytes` result
includes the complete requested span in `hex`. An `unresolved` result
can reflect an unqualified span such as COM entry IP `0x100`. A missing
span permits the next authorized interval. A changed owner or stop,
invalid reply or expired deadline ends sampling. Inspect `errors`
before using partial results. Any existing breakpoint remains in place.

In the [comparison fixture](../../tests/test_z_sample_bytes_exchange.py),
the loop at CS:9100h runs separately from the 64 data bytes at linear
address 9100h. A separate authored protected-mode demo observes
selector 8 on both emulators and leaves its role unqualified.
The [offline tests](../../tests/test_z_sample_bytes.py)
also check a protected EIP and reject a different high word.

* **Ordinary speed.** Use `--native-extensions` with a fork advertising
  `ordinary_sample_v1`. The result has `clock=ordinary`. Each interval
  begins at the preceding observation's actual guest time. From 0.5 ms
  a 2 ms request targets 2.5 ms. The emulator checks after a normal
  execution batch, so `guest_ns` can exceed `guest_target_ns`. A halted
  CPU can reach the target without another instruction. Existing stock
  binaries offer this operation only in deterministic mode.
* **Deterministic mode.** With `--deterministic`, each interval targets
  an absolute boundary. From 0.5 ms the same request targets 2 ms.
  An instruction may finish beyond the boundary.

Fast forwarding stays off. The limits are 1–64 probes, 1–100 guest
milliseconds per probe and one 1–60000 ms host budget. Defaults are
12, 1 and 5000 respectively. Cleanup can take additional time.

Only a confirmed timer stop owned by the current request permits
another interval. A previous timer stop, manual pause or breakpoint
stays in place. Active input, hooks, layers or a changed state can
prevent sampling. A direct request reports partial results. In a
recipe or queued operation, interruption halts the operation and the
reply includes `samples`. Inspect the current stop before deciding
what to do next. An uncertain dispatch is never retried.

See the [ordinary speed tests](../../tests/test_z_ordinary_samples.py)
for both real and virtual 8086 mode. The [deterministic and DOSBox-X
tests](../../tests/test_z_samples_exchange.py) check program entry and
interruption separately. DOSBox-X retains its own startup stop.

### Replay input and a checkpoint on either DOS debugger

Use an empty action file with `ACTIONS = {}` for a built-in route.
The controller owns the live session. A saved recipe records the verbs
and arguments. Each controller creates its own save while playing the
recipe. The [live test](../../tests/test_z_session_exchange.py) uses
the same recipe file to play A, B and restored A in a small VGA program
on both emulators.

The following sequence assumes a program already waiting for a key.
Check the program's response before continuing at each pause.

```jsonl
{"verb":"session-status"}
{"verb":"session-press","params":{"key":"a"}}
{"verb":"session-keyboard"}
{"verb":"run","params":{"guest_ms":165,"fast_forward":false}}
{"verb":"session-keyboard"}
{"verb":"session-save","params":{"slot":"A"}}
{"verb":"session-press","params":{"key":"b"}}
{"verb":"run","params":{"guest_ms":165,"fast_forward":false}}
{"verb":"session-restore","params":{"slot":"A"}}
{"verb":"session-status"}
```

* `session-status` returns the current run, backend, native state and
  available revision fields. Expect `stopped` on a paused DOSBox-X
  guest and `paused` on Rust-DOS. Check `slots` for local save names.
* `session-press` submits one lowercase physical key with optional
  `modifiers` such as `["shift"]` at default timing. It leaves the guest
  paused. Inspect `session-keyboard` for pending input and held keys.
  Even an empty queue cannot prove that the program consumed the key.
* [`session-click`](#click-a-cell-in-a-paused-frame) takes a paused
  screenshot and requests one click at the center of a grid cell.
* `session-save` binds the saved project artifact and SHA-256 to this
  controller. Use a name of 1–64 ASCII letters, digits, underscores
  or hyphens, starting with a letter or digit. Reusing a name requires
  `replace: true`. A failed replacement leaves the earlier binding
  intact. The old artifact still counts toward project storage.
* `session-restore` loads a slot from the same live controller. It
  cannot undo host file writes or rewind Python state. Recheck the
  current scene, input and debugger stops. DOSBox-X may need another
  completed frame before the screen is available. An explicit `run`
  can change the guest. Slot names expire when the controller closes.

All six verbs work in `capture-action`. Check `unavailable_reasons`
when a saved recipe is missing. Rust-DOS reserves Ctrl+F12 and
Ctrl+Shift+S for the emulator. A recipe using either chord is unavailable
on Rust-DOS. The controller checks known slot conflicts before a replay.
A trusted handler can still change the slots or queued work. The
[offline tests](../../tests/test_z_portable_session.py) cover fixed
argument checks and reporting of partial results. After any error,
inspect the current session before resubmitting a request.

### Click a cell in a paused frame

Choose a grid that divides the entire screenshot into whole cells.
For a program waiting for a button, this request targets column 3
and row 4 on a 16×10 grid. Coordinates start at zero.

```jsonl
{"verb":"session-click","params":{"x":3,"y":4,"cell_grid":[16,10]}}
{"verb":"run","params":{"guest_ms":250,"fast_forward":false}}
```

The controller captures one unannotated screenshot with hooks disabled.
Its center calculation gives (70, 90) on a 320×200 screen or (140, 180)
on a 640×400 screen. The reply retains the original `frame` artifact,
its digest, the logical `cell` and the measured pixel `x` and `y`. The
request uses this capture's mode ID and, when available, its frame ID.
Rust-DOS requires both. Choose `button` from `left` (default), `right`
and `middle`. The default `hold_ms` is 80. Supply an integer in 1–1000.

Before replaying a saved route the controller checks fixed click
arguments, `run` budgets and `expect-frame` options. It checks the
image contents and grid divisibility at their respective steps.
Check the scene with `expect-frame` first if a change
of layout could put a different control under the target.

Read `click` for the backend's acknowledgement. A queued click needs
a separate guest advance. On an `unconfirmed_click` error inspect the
retained target and the current program before sending more input.
The controller never retries a click. The [live test](../../tests/test_z_click_exchange.py)
observes one DOS press and one release at (140, 90) in the driver's
640×200 range. It checks one changed pixel, restores the guest and
replays the same route. The [offline checks](../../tests/test_z_session_click.py)
exercise invalid coordinates, stale replies and unavailable evidence.

### Match the DOS mouse coordinates

The default `placement` is `center`. That targets the center pixel
of the measured cell. Two programs can see different mouse coordinates
for the same cell. In a mode 13h test at pixel (319, 199), the ordinary
grid centers gave (638, 199) in DOSBox-X and (639, 199) in Rust-DOS.

For a program using the default DOS mouse range, request
`placement: "dosbox"` on one of the following full-screen grids.
DOSBox-X still receives the center. Rust-DOS receives the first
physical pixel of that same logical cell. The reply records the
requested placement and the actual pixel. The program may change
the mouse range or interpret positions differently. Read the guest's
response before deciding that two actions had the same effect.

| Known BIOS mode | `cell_grid` | DOSBox-X capture | Rust-DOS capture |
| --- | --- | --- | --- |
| 03h text | `[80,25]` | 720×400 | 640×400 |
| 13h graphics | `[320,200]` | 320×200 | 640×400 |
| 12h graphics | `[640,480]` | 640×480 | 640×480 |

```jsonl
{"verb":"session-click","params":{"x":319,"y":199,"cell_grid":[320,200],"placement":"dosbox"}}
{"verb":"run","params":{"guest_ms":175,"fast_forward":false}}
```

Identify the display before issuing the request. The controller checks
the grid and capture size on both backends. Rust-DOS also reports the
BIOS video mode, which must match. That check distinguishes text
from doubled graphics even though both can use a 640×400 capture.
The [paired test](../../tests/test_z_click_cells.py) uses the same
saved recipe and checks each button's press and release counts and
positions inside the DOS program.

### Repeat a click from a saved script

Use the same `placement` on `debug-click-frame`, Python
`session.click_frame` and the `click-frame` script step. For example,
on an 80×25 text screen this script targets the last cell and then
advances the program so it can process the click.

```json
{"format":"fdisbull-script-1","steps":[
  {"op":"click-frame","cell_grid":[80,25],"x":79,"y":24,"placement":"dosbox","as":"action"},
  {"op":"run","guest_ms":175,"timeout_ms":5000}
]}
```

The equivalent single debugger request below submits the click. Check
the `click` receipt. Deterministic Rust-DOS holds it until the next run.
With its default clock, Rust-DOS can report `delivered: true` immediately.
In either case advance the program and check what it actually read.

```jsonl
{"id":13,"method":"debug-click-frame","params":{"run":"RUN","cell_grid":[80,25],"x":79,"y":24,"placement":"dosbox"}}
```

With the default mouse ranges, the test program reads (632, 192) on
DOSBox-X and deterministic Rust-DOS. The annotated screenshot marks the actual input pixel,
(715, 392) for DOSBox-X or (632, 384) for Rust-DOS. The result records
`cell`, `placement`, `x` and `y`. Omitting `placement` selects the center.
Without `cell_grid`, coordinates are native pixels. Frame probes still
sample cell centers. A configured screenshot hook can advance the
guest during capture. Use `session-click` in Z for a stationary capture.

Use a literal grid and placement. A coordinate may refer to a prior
result, for example `$action.cell.column`. Script validation checks
the fixed options before the first operation. It checks the image
size, mode and resolved coordinates when the step runs. The
[live checks](../../tests/test_rust_dos_click_placement.py) verify the
marked image and the driver's recorded button presses and releases.

## Pass arguments or start in a subdirectory

Use `--arguments` with a JSON list for the DOS command tail and
`--guest-dir` when the program is in a folder below `--game-dir`. That
folder becomes the current directory. C: stays at `--game-dir`. Both
values are part of a checkpoint's identity.

## Debug a DOS/4GW program

Import the program with `--image le` and launch it with Rust-DOS as usual.
DOS first starts the 16-bit stub. Send `debug-le-entry` at that initial
stop, before arming controls, starting history or queueing input. It runs
until the extender has loaded the module, verifies the entry object,
restores the first stop and runs again to the program's own entry point.
Files written during the first pass are not undone.

```sh
fdisbull import /path/to/game/GAME/MAIN.EXE analysis.fdb --image le
fdisbull debug analysis.fdb --backend rust-dos --deterministic \
  --executable /path/to/rust-dos --game-dir /path/to/game \
  --guest-dir GAME --arguments '["-cC:/game/","-l0"]'
```

```jsonl
{"id":1,"method":"debug-le-entry","params":{"run":"RUN"}}
{"id":2,"method":"debug-breakpoint","params":{"run":"RUN","address":"0x7e019"}}
```

Breakpoints, value watches, memory reads and guarded memory edits then take
flat LE project addresses. Objects can have different displacements. Do not
derive a data address from the code object's base. Check the returned
`objects` and `unplaced_objects` before using an address. The debugger
compares file-backed code with its relocated bytes and derives data bases
from the matching operands. Each use samples the code and those operands
again. Data bytes can change while the program runs. A new placement
requires fresh evidence. Run `debug-le-map` after every state restore,
including a restore in the same session.

This route requires paging off and a module below 16 MiB. Code layers,
instruction rewind and register edits are refused for LE projects. Traces keep
32-bit fetches as `protected-unmapped`. The [LE tests](../../tests/test_rust_dos_le.py)
use an authored module. The [live test](../../tests/test_rust_dos_le_synthetic.py)
loads two objects at different offsets, checks that a guarded write changes
only the intended byte, and observes the program writing its result.
It uses a [small DOS loader](../../tests/fixtures/le_synthetic.asm) that starts
in real mode and enters flat 32-bit protected mode itself. Run it with
`RUST_DOS_BIN` set to a stock build or `FDISBULL_NATIVE_RUST_DOS_BIN` set to
the extended fork. NASM can rebuild the loader from source.

Set `FDISBULL_LE_GAME_DIR` and `FDISBULL_LE_PROGRAM` to repeat the entry
check with your own DOS/4GW program.

For an example of a native call after relocation, see the
[counter test](../../tests/test_z_rust_le_near.py). In the extended fork,
the Z controller's near-call operations take **runtime** addresses.
The test reads the relocated routine at runtime address `0x210040` and
checks the same bytes at LE project address `0x10040`. The two-site watch
sees the second call use the first return value even after a separate
replay changes the counter. Use only an observed flat 32-bit near call
with a known signature. The program's data writes survive a restored
caller.

Rust-DOS enforces protection that DOSBox-X ignores. A program that writes
through CS stops with #GP there. Check the faulting bytes before treating a
crash as an emulator or debugger fault.

## Select the DOS CPU environment

The default launch uses the emulator's built-in configuration and starts
the tested programs in V86 on stock 1.10.0. For a [real-mode session](../../tests/test_rust_dos_realmode.py)
add `--real-mode`, pass `real_mode: true` on `debug-launch` or use
`real_mode=True` with the Python debugger. This disables EMS in a private
configuration outside the guest mount. Programs that need EMS may behave
differently. The debugger requires both the status and the stopped CPU to
report real mode at entry. Later mode changes remain possible.

The DOS startup banner can include the host configuration and mount
paths. Each private configuration sits beneath a directory named for
its SHA-256, keeping the displayed suffix stable across fresh launches.
For text or RGB comparisons, use the same guest directory as well.
Changing the mount location can change the banner before the first
instruction runs. The adapter preserves the native pixels and text.

Both CPU environments support both clocks. Use the same environment and
clock when reopening a checkpoint. A fork selects the recorded environment
automatically. Neither a saved state nor a launch flag establishes the
mode of every subsequent instruction.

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
or `guest_tsr`, Rust-DOS can already be showing the shell. Loading a
save of that state can reproduce the shell perfectly. Capture the
program's last picture while it is still active. A useful stop in an
authored program is the final DOS interrupt, before it executes.
Check that input has drained before saving. If quitting leaves a key
release pending, a strict save can fail. You can still load an earlier
live checkpoint, check the input queue and try another branch.

### Request fast-forward

For longer intervals, launch in deterministic mode and opt in per run.
For example, this requests up to three seconds of guest time.

```jsonl
{"id":20,"method":"debug-run","params":{"run":"RUN","guest_ms":3000,"timeout_ms":20000,"fast_forward":true}}
```

The [profile worker](../../src/fdisbull/rust_dos_acceleration.py) uses the
same executable, game mount and CPU settings in a temporary second process.
Its private game profile requests a fast wait without sending any keys.
The original stays paused until the worker stops. Strict saves and loads
transfer the machine in both directions. The adapter compares guest clocks,
registers, segment caches and a digest of the first 640 KiB of physical RAM,
checks the mounted files, and rearms execution breakpoints and the program
exit stop. It also checks the [open files](../../tests/test_rust_dos_fast_files.py)
of the two owned processes for matching identities, access modes and
positions. This uses the system `lsof` on macOS or procfs on Linux.
If the first transfer cannot establish continuity, the interval stays in
the original process. Live file checks have been tested on macOS.
Both processes share the writable game directory. **File changes
survive a restore.** Use a private copy with no other writers.

Read the top-level `outcome` and `acceleration.worker_stop` for the actual
run. The original process reports a `load` stop. A worker operation ID
belongs to that worker. `fast_forward_effective` requires two consecutive
observed fast batches in the emulator's frame history. An early breakpoint
can arrive before either batch. On long intervals, the adapter reads
consecutive pages while waiting for the same operation. If a record is
lost or the final time differs from the live stop, it reports incomplete
evidence. Inspect `acceleration.frame_pages` and `acceleration.batching`.
This checks guest pacing. Starting a second
process and transferring state can cost more wall time than an ordinary run.

Requests outside 500–600,000 guest ms or with under one second for startup
use ordinary execution. So do many active controls, pending input, existing
trace history and a mounted `AUTOEXEC.BAT`. Check `acceleration.reason` when
`method` is `ordinary`. When a worker may already have run, an uncertain
transfer closes the session without replaying the interval. Pause and
state verification have a separate cleanup allowance after a host timeout.
See [continuation tests](../../tests/test_rust_dos_fast_run.py) and
[input delivery tests](../../tests/test_rust_dos_fast_input.py).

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
`{"op":"run","expect":"guest_exit","timeout_ms":3000}`. A DOS script
with no backend tag can use `guest_exit` or `guest_tsr` on both emulators.
`stop.exit_code` gives the reported byte and `stop.exit_code_source`
identifies the original field. Check the native record in `stop.guest_exit`.
A Rust-DOS child returning to its parent reports `program_exit`.
Closing the debugger alone provides no guest exit evidence. A failed
script that sent keyboard input closes the emulator to avoid leaving
keys held. See the [saved script test](../../tests/test_rust_dos_script.py)
for an end-to-end example.

## Observe input and frames

For [portable screenshots](../../tests/test_rust_dos_screenshot_encodings.py)
use `debug-screenshot` with `encoding` set to `png`, `png-indexed` or
`rgba-zstd`. On Rust-DOS all three start with a checked RGB24 frame.
The indexed option keeps at most 256 exact colors and refuses larger
palettes. A request for `rgba-zstd` archives an opaque RGBA PNG like
the DOSBox-X decoder. The Rust-DOS transport stays uncompressed.
Inspect `requested_encoding`, `native_transport_encoding` and `encoding`
to distinguish the request, transfer and artifact. A labeled grid is a
separate RGB PNG. Its `coordinate_grid` records the source hash and
encoding. Keep the original for pixel comparisons.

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

In deterministic mode a positioned click or button press moves and
presses at the same input tick. To give a game time to react to a hover,
move first, run for the intended interval and inspect the new frame
before pressing. A short press still needs a guest input tick before
release. The [pointer tests](../../tests/test_rust_dos_input.py) check
the button mask from inside a DOS program, including after a restore.
When available, `pointer_observation.guest_xy` and `buttons` describe
the mouse driver. A missing reading stays unknown. Driver state alone
cannot establish that the program saw a press.

On both DOS backends `debug-click-frame` accepts an optional
`cell_grid: [columns, rows]`. With this option `x` and `y` are zero-based
column and row numbers. The grid must divide the captured image into
whole cells. The result preserves the requested `cell` and reports the
actual pixel target in `x` and `y`. Without this option, coordinates
remain screenshot pixels. The annotation spacing `grid_step` is independent.

```jsonl
{"id":12,"method":"debug-click-frame","params":{"run":"RUN","x":40,"y":12,"cell_grid":[80,25]}}
```

Use the same `cell_grid` with `debug-frame-probe` or the `frame-probe` script
operation. Each point selects the center of one cell. For a mode 13h
display, specify the known 320×200 layout. This also works if a backend
returns a 640×400 capture with doubled pixels.

```jsonl
{"id":13,"method":"debug-frame-probe","params":{"run":"RUN","points":[[75,107],[107,107]],"cell_grid":[320,200]}}
```

The result preserves the requested `cell` pair, actual pixel `x` and `y`,
and raw `rgb` in each sample. With a grid it also reports `rgb6`, the
high six bits of each channel. For example, the original Snake head
was [85, 255, 85] in DOSBox-X and [84, 252, 84] in Rust-DOS. Both
give [21, 63, 21]. This comparison loses the low two bits and cannot
establish exact RGB equality or identify a palette index.

### Share a screen check between debuggers

For a known linear mode 13h display, save an original PNG with `frame`
on one backend. At the same program milestone on the other backend,
compare a stable rectangle. The following Z request checks the top
left 160 × 32 cells in an image supplied by the caller.

```jsonl
{"verb":"expect-frame","params":{"reference":"evidence/first.png","box":[0,0,160,32],"comparison":"mode13h-rgb6"}}
```

The box uses zero-based 320 × 200 coordinates with exclusive right
and bottom edges. Each PNG can independently be 320 × 200 or 640 × 400.
Every covered 2 × 2 cell of a doubled image must be uniform in raw RGB.
The selected area must be opaque. Indexed PNGs are compared by color.

* `mode13h-rgb6` compares the high six bits of each channel. A blue
  value of 170 and one of 168 both give 42.
* `mode13h-rgb8` requires every channel to agree at full precision.
* `native`, the default, uses physical pixels and matching dimensions.
  Only this mode accepts a nonzero `max_mean_error`.

Read `different_pixels` and `rgb8_different_pixels` together.
`first_difference` and `first_rgb8_difference` give the first affected
logical cell and both original colors when present. Matching colors do
not establish equal video bytes, palettes, input delivery or guest time.
Use a frame probe for those video bytes. An invalid reference is rejected
before capture. A mismatching capture retains the evidence and stops
the route. If export fails, look for `frame_expectation.frame.artifact`
in the error reply.

`expect-frame` bypasses screenshot hooks to keep the guest paused. A
normal `frame` request still honors the configured hooks. The
[live test](../../tests/test_z_vga_exchange.py) queues a key and checks
that the dot it erases stays visible until a normal screenshot runs
the guest through its hook.

### Compare planar VGA graphics

Use the BIOS mode the program selected. A 640×400 PNG can represent
several different screens. The comparison uses the mode you give it.
For example, check a complete 640×200 mode 0Eh image against a paused
capture with two physical rows per logical row.

```jsonl
{"verb":"expect-frame","params":{"reference":"planar.png","box":[0,0,640,200],"comparison":"mode0eh-rgb8"}}
```

| BIOS mode | Logical size | Accepted PNG sizes | Comparison names |
| --- | --- | --- | --- |
| 0Dh | 320×200 | 320×200 or 640×400 | `mode0dh-rgb6`, `mode0dh-rgb8` |
| 0Eh | 640×200 | 640×200 or 640×400 | `mode0eh-rgb6`, `mode0eh-rgb8` |
| 10h | 640×350 | 640×350 | `mode10h-rgb6`, `mode10h-rgb8` |
| 12h | 640×480 | 640×480 | `mode12h-rgb6`, `mode12h-rgb8` |

Use logical pixels and exclude the right and bottom edges. Either
image can have the larger size. Check `reference_scale_xy` and
`frame_scale_xy` for the measured horizontal and vertical scales.
In mode 0Eh a doubled row gives `[1,2]`. Adjacent columns stay
independent. In mode 0Dh a doubled image gives `[2,2]`.

Every physical copy of a selected pixel must agree at all eight
bits before the optional six-bit comparison. A mismatch within a
block gives `nonuniform_pixels` and its logical `invalid_cell` on
the captured side. An invalid reference prevents capture entirely.
Use `rgb6` for the upper six bits or `rgb8` for all eight. The
threshold must be zero. Both comparisons require opaque pixels.
Neither reads the guest planes or infers a palette index.

The [live exchange](../../tests/test_z_planar_exchange.py) checks
the last dot in each mode in both directions and erases it with a
key. Its fork cases require a build that reports active RGB8 in
these four modes. The [image cases](../../tests/test_z_planar_comparison.py)
include a one-bit change in a duplicated row.
The [recipe checks](../../tests/test_z_planar_recipes.py) confirm
the logical bounds before dispatching any earlier step.

### Compare 80-column text

Use this check when the guest is known to be in 80×25 VGA text mode
with 16 scan lines per row. DOSBox-X can render nine pixels per
character and Rust-DOS eight. The following request compares the first
six characters on the first row of a paused screen.

```jsonl
{"verb":"expect-frame","params":{"reference":"greeting.png","box":[0,0,48,16],"comparison":"text80-rgb6"}}
```

Supply a 640×400 or 720×400 PNG on either side. Use the same logical
640×400 coordinates for both, with the right and bottom edges excluded.
The check compares the first eight pixels of each character row and
includes the cursor if visible. Use `text80-rgb6` for the high six bits
of each RGB channel or `text80-rgb8` for all eight. Both require
`max_mean_error=0`. A match covers the selected pixels only. It does not
identify text mode, decode the characters or establish cursor phase.

For a 720-pixel image, each selected eighth pixel also requires an
opaque ninth pixel that is black or repeats the eighth pixel exactly.
This check uses all eight bits even in `text80-rgb6`. Any other spacing
invalidates the comparison. Inspect `reference_cell_width`,
`frame_cell_width`, `reference_spacing` and `frame_spacing` for the
measured widths and separate counts of black and repeated pixels.
Black takes precedence when both apply. The spacing pixels do not
contribute to the comparison. Use `native` to include them on two
images of equal size.

#### Compare a whole screen when a text cursor blinks

Keep the default strict comparison when a cursor change matters. If a
known cursor blinks on a uniform background, declare its complete
shape. This request keeps the full bottom row in the comparison.

```jsonl
{"verb":"expect-frame","params":{"reference":"board.png","box":[0,0,640,400],"comparison":"text80-rgb6","cursor_band":[0,24,13,14]}}
```

`cursor_band` takes the zero-based column, row, first scanline and
last scanline, with **both scanlines included**. Here the band covers
pixels 0 through 7 on lines 397 and 398. Only `text80-rgb6` accepts
this option. The whole band must fit inside the selected box.

A strict match sets `strict_match` to true and leaves
`cursor_band.applied` false. Otherwise a match requires every pixel
in the band to change from one common six-bit color to another and
every other pixel to agree at six bits. A partial band, a second color
pair or any outside change fails. The ninth-column checks still apply.

When the band accounts for all differences, the result gives
`reason="declared_cursor_band"`, `strict_match=false` and
`cursor_band.applied=true`. The report retains both hashes, the
original difference counts, first differing pixels and mean error
across the full selection. The band records its six-bit colors and
the number of differences inside and outside it. Pixels alone cannot
establish whether the change came from a cursor.

The [live test](../../tests/test_z_text_exchange.py) prints `HELLO?`,
waits for a key and prints `HELLO!`. The first difference must fall
inside the sixth character. The
[image checks](../../tests/test_z_text_comparison.py) also exercise
partial columns, cursor changes and invalid spacing.

### Read VGA memory alongside pixels

For a known linear mode 13h screen, request the byte at each logical
pixel in the paused guest. Use the same script on either debugger.

```jsonl
{"id":14,"method":"debug-frame-probe","params":{"run":"RUN","mode13h":true,"cell_grid":[320,200],"points":[[0,0],[1,0],[319,199]]}}
```

Each sample adds `vram_offset` and `vram_byte`. The `mode13h.sha256`
digest covers the 64,000 bytes starting at A000:0000, including any
software cursor there. The debugger checks the BIOS mode byte, capture
geometry and pause identity. This request assumes the application uses
the standard 320×200 linear layout. Avoid it for Mode X, banked or
scrolled displays. The BIOS mode alone cannot prove that layout.

Rust-DOS builds advertising `vga_dac` also supply the palette mask, bit
depth and table digest. Each sample looks up the masked byte in that
table. Compare `dac_rgb` with `rgb6` for six-bit components and `rgb`
for eight. A missing table gives `mode13h.dac: null` and no match flag.
Two [different bytes can have the same color](../../tests/test_rust_dos_mode13.py).
A frame can also predate the current memory or palette. A mismatch in
`dac_matches_rgb` preserves both observations. The debugger never
infers a guest byte from the image or substitutes a PNG palette index.

### Compare logical cells and input

Rust-DOS samples one checked frame. DOSBox-X first queries the frame
dimensions, then checks that the session, state revision, mode, frame and
dimensions still match when the samples arrive. A visible cursor can cover
game pixels. The [saved Snake route](../../tests/test_rust_dos_portable_snake.py)
moves it above the board with an extra click, checks the guest mouse event
count and compares all 600 tile centers to the expected game state. It
also verifies the game's own mouse coordinates after each control click.

In the [mode 03h comparison](../../tests/test_rust_dos_display_coords.py)
the 80×25 click targets pixel (324, 200) on a 640×400 Rust-DOS frame and (364, 200)
on a 720×400 DOSBox-X frame. Both guest programs report the requested
cell. Raw INT 33h coordinates differ and an exact cell edge can select
a neighboring column. The grid is caller-specified. Verify it against the
current layout before applying a stored route.

`debug-status` preserves the native `mouse` object and exposes
`pointer_observation`. Check `position_reported` and `buttons_reported`
before using `guest_xy` or `buttons`. Stock 1.10.1 at `400c2ee7` reports
only steering in this object, so the other values remain unknown. The
[drag test](../../tests/test_rust_dos_input.py) records the DOS driver's
INT 33h coordinates and button mask in the program itself on both versions.
An input request uses screenshot pixels and does not prove the guest's
mouse coordinates.

A deterministic input can return `held: true` while queued. Pass its numeric
`op` as `operation` to `debug-input-result` after advancing the guest.
The live session tracks up to 4,096 recent operations. Verify the program's
response separately with a pixel, register or memory observation. Release
owned keys before typing text. A press cannot release a leased modifier.
The emulator consumes Ctrl+F12 and Ctrl+Shift+S without Alt. The adapter
refuses these combinations, including those formed with held keys.

For [deterministic pacing](../../tests/test_rust_dos_paced_input.py),
pass `hold_ms` and `gap_ms` to the keyboard action. Durations round up to
10 ms guest ticks. A single guarded batch queues the key and modifier
edges, with a gap only between strokes. Inspect `pacing` for the nominal
durations. A busy keyboard controller can add delay. Deterministic
`keyboard.type` schedules the [default 40 ms hold and 40 ms gap](../../tests/test_rust_dos_portable_keys.py)
as well. It can append default text to an existing queue, in which case
`queued` counts the entire queue. Custom pacing requires an empty queue.
For scripts shared with DOSBox-X, let the previous operation finish first.
A queue count of zero can precede the final delivery receipt. In ordinary
clock mode, default text uses the native typing service.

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
  zero for an entry outside the file-backed module).
- Write watches detect changes over 1–256 bytes. A write of the same value
  can go unnoticed. The server supports 1, 2 or 4 bytes directly. For
  [other lengths](../../tests/test_rust_dos_ranges.py) the adapter combines
  nonoverlapping native watches in conventional DOS RAM. Use bounded runs
  or steps. A store across a chunk boundary produces one logical stop.
  Inspect `stop_reason.range_change` for the previous and current bytes,
  changed offsets and refreshed native watches. If a store reaches several
  logical ranges, `range_changes` contains each ID in registration order.
  Check `execution_breakpoint_ids` for a simultaneous execution point at
  the paused PC. A step can report both a watch and `completed: true`
  when it reached the requested count. Delete the whole range by its
  returned ID. Remove it before native tracing, draw history or rewind.
- Use `debug-run` and `debug-wait` with bounded guest time and a host
  timeout. The clock comes from the emulator. Use bounded runs to
  dispatch paused debugger hooks.
- Paused 16-bit real-mode and V86 sessions support transient edits.
  `debug-write-memory` requires `address`, `data_hex` and matching
  `expected_hex` for conventional memory from 0x500 through 0x9FFFF.
  For `debug-write-registers`, pass e.g.
  `"registers":{"ax":{"expected":"0000","value":"1234"}}`.
  AX, BX, CX, DX, SI and DI accept legacy hexadecimal words. DOSBox fork
  names (EAX through EDI, EBP, ESP, 16-bit EIP, segments and FLAGS) take
  unsigned integers or explicit `0x` values with lowercase register names.
  Combining a word and its full register in one request is invalid. Both
  operations check the paused state sequence, read back changes and leave
  the static version intact.
- `debug-trace` records up to 10,000 instruction fetches. Use
  `event-trace-query` or `event-search-start` on the trace artifact after
  reopening the project. A verified site needs a qualified address and
  matching relocated instruction bytes. Modified or unmapped bytes cannot
  establish a static site. An observed next fetch can show a branch target
  or fallthrough. Instruction completion remains unknown.
  Stock trace records omit the processor control registers. With
  `--real-mode` each native fetch therefore gets a separate stopped CPU
  sample. The adapter checks the registers, instruction counter, CR0 and
  code segment before mapping a real-mode site. The extra requests share
  one deadline. Start with a small count such as 16. The default profile
  uses a bulk trace and projects only qualified V86 sites.
- For a [saved route shared with DOSBox-X](../../tests/test_rust_dos_portable_route.py),
  choose `debug-trace` with `view: "before-last"`. A native DOSBox-X
  count of two leaves the second instruction pending. A native Rust-DOS
  count of two advances through both fetches. With `before-last`, Rust-DOS
  requests one fewer fetch, then checks the original instruction at the
  paused PC. A count of one observes the current instruction without
  stepping. Compare `metadata.trace_window.complete`, `observed_count`
  and `pending_project_address` on both backends. A stop outside the
  verified DOS image can leave the Rust-DOS window incomplete.
  The Rust-DOS artifact stores the final observation in `pending` with
  `native_fetch: false`. Only its native prefix contributes to
  `metadata.event_count`, event search and observed branch edges.
- To [search live RAM](../../tests/test_rust_dos_search.py), pass a linear
  range and explicit `task_id` to `debug-memory-snapshot`. Use
  `memory-search-start`, take another
  snapshot, then `memory-search-refine` and `memory-search-results`.
  A selected candidate can supply a one-shot edit plan or a finite rule.
  `debug-memory-rule-tick` checks it once at a stop. In deterministic mode,
  `debug-memory-rule-run` starts immediately, rounds subsequent intervals
  up to meet the requested duration and checks the elapsed guest time
  before each new tick. An intervening hook, exit or other stop ends the
  run. A rule refuses to write after a change of pause, even if all
  the bytes selected by the rule still match.

## Inspect a protected-mode guest

Start the original COM or MZ image in DOS. If it enters protected mode,
read `debug-registers` and check `cpu_mode`, `address_context.code_bits`,
`paging_enabled`, `a20_enabled` and the full `instruction_pointer`.
CS is now a selector. DOS paragraph addresses, source breakpoints and
the checked 16-bit instruction view cannot establish protected code sites.

- For a [native trace](../../tests/test_rust_dos_protected_trace.py), use
  a small `count`. A real-mode launch or a trace started in protected
  mode pairs individual fetches with stopped CPUs. A mode switch can
  leave a 16-bit protected fetch before a jump installs a 32-bit code
  segment. Check each event's `code_bits`, selector and EIP. A verified
  `protected-unmapped` row can answer mnemonic, segmented-PC and register
  queries after restart. Its project address, source site and instruction
  completion remain unknown. A bulk V86 trace cannot establish a protected
  mode from fetch records alone.
- Use `debug-bind-runtime-memory` with `space: "physical"` when you have
  independently identified the guest RAM and a byte witness. A
  [linear binding](../../tests/test_rust_dos_protected_binding.py) requires
  paging off. The witness, program and capture epoch must still match at
  each read. After a checkpoint load, establish a fresh binding. Use
  `debug-write-runtime-memory` with the expected bytes for guarded live
  edits. A verified receipt requires the native reply, data and final
  witness to agree at the same pause. This edit leaves the static image
  alone.
- For [paged linear snapshots](../../tests/test_rust_dos_protected_ram.py),
  give `debug-memory-snapshot` a `task_id`. The adapter reads two levels of
  386 page tables and checks the data through each physical frame and
  the linear view. Look at `capture.pages`. A subsequent search edit
  rechecks the mapping and bytes. It refuses read-only frames, aliases
  within the observed region and the page tables used for that region.
  Large pages, PAE, missing pages and paging with A20 off are unsupported.
  A snapshot cannot identify the lifetime of an allocation.

These RAM operations cover conventional addresses 0x500 through 0x9FFFF
and installed extended RAM from 1 MiB up to 16 MiB, exclusive. Extended
RAM requires A20 enabled and either a physical address or a protected
linear address. A paged address must translate entirely into qualified
RAM. Physical reads use guest addresses. DOSBox-X and Rust-DOS can load
the same program at different physical addresses.

The [two-frame program](../../tests/test_rust_dos_protected_binding.py)
places one doubleword across two nonadjacent pages. Its own response
checks the edited value. The test also verifies that the untouched
physical neighbor still contains its sentinel.

## Read a stop

Runs and steps expose the shared `fdisbull-debug-stop-1` record under
`stop`. Check `trigger`, `registers_stage`, `causing_instruction` and
`resume_pc` before interpreting a memory change. A native value change
has no proven causing instruction. A partial REP restart marks its paused
register edits. A process exit has no final target register snapshot.
Use `stop.source` to distinguish the owner, profile worker and paused
substitutions. `native_stop` retains the original native stop when one was
observed. `status.stop` can describe an earlier pause after a substitution
or a later state load after worker execution.

## Step into or over a call

Use `debug-step` on the live run or `step` in a saved route.
The default `mode` is `into`. For a script shared between native
DOSBox-X and Rust-DOS, use 1–10,000 ordinary steps or a single
`over` at a verified, unprefixed near CALL in the original 16-bit
module. Start without active layers, hooks, histories or held inputs.

```jsonl
{"id":30,"method":"debug-step","params":{"run":"RUN","mode":"over","timeout_ms":5000}}
{"id":31,"method":"debug-registers","params":{"run":"RUN"}}
```

Check `completed`, `steps`, `requested_steps` and `outcome`. A call
can run many guest instructions in one requested unit. Both adapters
check the fallthrough PC and stack. This confirms the observed return
boundary. It cannot identify which RET, if any, the guest used.
A return that adjusts the stack can remain unconfirmed.
The [nested-call route](../../tests/test_rust_dos_portable_step.py)
reaches the same pending store in 18 individual steps and one over.
An operator breakpoint in the inner call keeps both return words
on the live stack for inspection.

Both debuggers also accept a single `over` at these original,
unprefixed interrupts. Check the service register before stepping.

| Instruction | Required value | Operation |
| --- | --- | --- |
| `INT 10h` | `AX=0013h` | Set VGA mode 13h |
| `INT 10h` | `AH=0Fh` | Query current video mode |
| `INT 33h` | `AX=0003h` | Query mouse buttons and position |

The [shared video script](../../tests/test_rust_dos_portable_video.py)
checks three continuations, observes the pending mouse store, then
compares a VGA memory byte with the corresponding pixel. It checks
coordinates against each guest's own registers. DOSBox-X checks the
stack frame range and runs to a named continuation for these services.
Inspect `interrupt.vector` and `interrupt.ax` on its result. The
evidence does not identify an IRET or establish which handler ran.
DOSBox-X still refuses a low-level `into` at software interrupts.

- [Rust-DOS](../../tests/test_rust_dos_step_over.py) checks the initial
  native fetch and stopped CPU. Inspect `icount_delta` separately.
  Qualified cases also include a DOS interrupt, LOOP and repeated
  strings. A native stop called `breakpoint` can describe the temporary
  return target. Check `outcome` for a simultaneous operator point.
  A lost reply or timeout after dispatch can leave a native operation
  running, so the adapter closes that process without trying again.
- [DOSBox-X](../../tests/test_dos_step.py) uses a named execution point
  and normal continuation for the call. It checks removal of that point
  and preservation of the operator controls. A confirmed timeout pause
  leaves an inspectable stop. If the guest exits with that point armed,
  DOSBox-X cannot remove it from the terminated guest. The adapter
  records the exit and closes the owned emulator.

A script stops if the requested step count was incomplete. A breakpoint,
watchpoint or hook can coincide with a completed count. The route can
inspect registers and memory there. To continue in the same route,
declare the expected outcome on that step, for example
`{"op":"step","mode":"over","expect":"breakpoint"}`. Use `expect:"step"`
if only an ordinary completion should pass.
When Rust-DOS reports `coincident_operator_stop: true` after a hook,
an independent point fired as well. Even `expect: "hook"` only allows
diagnostic reads and assertions until a new request. This applies to
both stepping and running with `stop_on_hook`.

## Choose a data stop

For broad runs use `debug-watchpoint` or `debug-breakpoint` with
`access: "w"`. Both use the native value-change watch. Its result keeps
`outcome: "watchpoint"`. A breakpoint request also reports
`stop_reason.kind: "breakpoint"` so a DOS script can retain its default
expectation. Inspect `stop_reason.observation` before interpreting the stop.

For a short sequence where a read or an unchanged write matters, use the
instruction view. This example stops after a supported access overlapping
a two-byte range at project address 1000:0140. Start near the instruction
of interest and delete all native points and layers first.

```jsonl
{"id":9,"method":"debug-breakpoint","params":{"run":"RUN","address":"1000:0140","length":2,"access":"rw","view":"instruction"}}
{"id":10,"method":"debug-run","params":{"run":"RUN","timeout_ms":10000}}
{"id":11,"method":"debug-delete-breakpoint","params":{"run":"RUN","breakpoint_id":"ACCESS_ID"}}
```

Replace `ACCESS_ID` with the ID from the first reply. A hit includes
`stop_reason.data_access` with original and final bytes and the causing
instruction. Reads and combined requests select this mode automatically.
Each run or step request checks up to 128 transitions by default in the
mapped original image. To stop at an analyzed instruction as well, register an
`access: "x"` point with the same explicit view. A resume checks the next
PC after a transition. A data hit and an execution target at that PC
share one stop, with IDs in registration order. Inspect
`stop_reason.execution_boundary` for the paused instruction before it
runs. A multi-step request stops early on a hit and reports `completed`
only if it reached the requested count.

For a longer search, set one or both limits on the **first** point in
the `instruction` view. Other points inherit the limits. They cannot
change them until you remove the last point. Saved experiments preserve
both limits. The watched range itself remains 1–256 bytes.

```jsonl
{"id":29,"method":"debug-breakpoint","params":{"run":"RUN","address":"1000:0140","length":2,"access":"rw","view":"instruction","max_steps":2048,"max_string_bytes":4096}}
{"id":30,"method":"debug-run","params":{"run":"RUN","timeout_ms":20000}}
```

- `max_steps` accepts 1–10,000 instructions. The result
  `instruction_budget` leaves the guest paused without a matching stop.
  The [search limit test](../../tests/test_rust_dos_access_blocks.py)
  stops before an unchanged write at 9,999 instructions. A limit of 10,000
  includes the write and leaves the following read pending.
  The host timeout remains in effect. With a limit above 128 and no
  guest time request, the debugger can group up to 128 register-only
  operations and local branches per native step request. It stops the
  group before a data operand, an unsupported instruction or a change
  of execution mode, and at the next execution breakpoint.
  Each fetch, instruction byte sequence and register file must match
  the prediction. Real-mode control registers and segment caches are
  sampled at the endpoints. An uncertain batch is never replayed.
  Inspect `batched_steps` and `native_batches`. The
  [loop comparison](../../tests/test_rust_dos_access_blocks.py)
  finds an unchanged write after 1,027 instructions.
- `max_string_bytes` accepts 1–65,535 bytes **per operand**. The default
  is 256. This bounds debugger reads of the full potential range, even
  when a comparison might end early. [Large transfer checks](../../tests/test_rust_dos_long_strings.py)
  cover a 65,535-byte copy, word and dword transfers and a descending
  search that inspects only 513 of 8,192 requested bytes. The debugger
  matches only the range the program traversed.

Supported [scalar forms](../../tests/test_rust_dos_extended_scalar.py) include
MOV, INC, DEC, CMP, TEST, ADD, ADC, SUB, SBB, AND, OR, XOR, NOT, NEG,
XCHG, MOVSX, MOVZX, SETcc, MUL, IMUL, DIV and IDIV. They support
one explicit 8-, 16- or 32-bit memory operand through DS, CS, ES or SS.
Qualified [FS and GS overrides](../../tests/test_rust_dos_fs_gs.py) can
select ordinary scalar operands inside verified DOS segments.
In addition to 16-bit addressing, a single 67h address-size prefix can
select a [32-bit effective address](../../tests/test_rust_dos_address32.py)
for a scalar operand. The full offset after base, scaled index and
displacement arithmetic must fit with its operand inside a verified
64 KiB DOS segment in conventional RAM. Inspect `address_bits: 32`.
Checked execute substitutions can use the same explicit scalar addresses.
The [indexed shift and bit tests](../../tests/test_rust_dos_indexed_bits.py)
exercise 67h addressing with scales, segment overrides and signed bit
displacements. The nominal bit base and complete selected element must
both fit the segment. See below for the separate string address rules.
For native steps the collector checks the actual fetch,
full resulting register file, value readback and defined arithmetic flags.
It refuses zero divisors and quotient overflow before dispatch.
[Shifts and rotates](../../tests/test_rust_dos_shifts.py) cover SHL, SHR,
SAR, ROL, ROR, RCL and RCR by one, a constant or CL. A masked zero count
does not fire a data point. The collector can follow
unprefixed 16-bit near jumps, Jcc, JCXZ and LOOP variants with verified
destinations and carry changes from CLC, STC or CMC.
[Bit tests and updates](../../tests/test_rust_dos_bits.py) include BT, BTS,
BTR and BTC. A signed bit offset in a register can select a preceding
or following word or dword. An unchanged set or reset still counts as
a write. Immediate offsets must fit the operand. BSF and BSR require a
nonzero source. These operations reject LOCK and index adjustments
that would wrap the selected DOS segment.
[Decimal adjustments](../../tests/test_rust_dos_decimal.py) include
unprefixed DAA, DAS, AAA and AAS and base-ten AAM and AAD. Each runs
outside register batches. The adapter checks only architecturally
defined flag bits and preserves undefined bits during substitutions.
[XLAT](../../tests/test_rust_dos_xlat.py) reads the byte indexed by BX
and the original AL, preserving the other bytes of EAX and all flags.
For [stack access](../../tests/test_rust_dos_stack.py), it checks direct
near CALL, near RET with optional cleanup, word register or immediate PUSH,
word register POP, PUSHF, PUSHA and POPA. POPA reports two ranges consumed
by registers and omits the discarded SP slot.
[Dword stack operations](../../tests/test_rust_dos_dword_stack.py) accept
a single 66h operand-size prefix for PUSH and POP of general registers
other than ESP, PUSH of a dword or sign-extended byte, PUSHAD and POPAD.
The stack still uses 16-bit SP. PUSHAD saves the original full ESP.
POPAD skips the saved ESP slot when matching read stops.

[Indirect near CALL and JMP](../../tests/test_rust_dos_near_access.py)
accept a 16-bit register or word in memory. The destination must stay in
the mapped image. A memory CALL reads the target before writing its return
address. Word PUSH and POP also support memory, including indexed operands.
Inspect `stop_reason.data_accesses` for both transfers in execution order.
The checked word transfers reject explicit SP, stack wrap, prefixes and
overlap between the explicit word and the stack slot.

[Segment transfers](../../tests/test_rust_dos_segments.py) include ordinary
word MOV, PUSH of all six segment registers, POP of DS, ES, FS or GS,
LDS, LES, LFS and LGS. The collector checks loaded segment caches even
when a selector stays the same. Segment loads require a native step.
[Far calls, jumps and returns](../../tests/test_rust_dos_far.py) cover
checked 16:16 transfers between mapped parts of a DOS image, including
relocated MZ pointers and RETF with stack cleanup. A checked execution
point matches the mapped address even when a far return changes the CS:IP
spelling. The stop preserves the observed pair.

An unprefixed [16-bit LEA](../../tests/test_rust_dos_frame.py) calculates
the effective offset without triggering a data stop.
[ENTER](../../tests/test_rust_dos_enter.py) accepts unprefixed word forms
with nesting 0 through 31. For levels 2 and above, each copied ancestor
word must lie on the caller's stack at or above the original SP. The
adapter checks each source word and corresponding push. It rejects
overlap with the new frame, wrapping and high-bit nesting aliases.
Only the pushes write memory. Reserving local space
does not trigger a write. LEAVE reads the saved
BP at SS:BP, then advances SP past the saved word. The adapter checks the
full register file including the unchanged upper halves.

The [string checks](../../tests/test_rust_dos_strings.py) cover CLD, STD
and byte, word or [dword](../../tests/test_rust_dos_dword_strings.py)
MOVS, LODS, STOS, CMPS and SCAS. By default the indexes and counts use 16 bits.
One [source segment override](../../tests/test_rust_dos_string_sources.py)
can select CS, DS, SS, ES, FS or GS on MOVS, LODS and CMPS. The destination
still uses ES. With ES on both sides of CMPS the two offsets advance
independently.

In the ordinary `instruction` view a single 67h address-size prefix
selects [32-bit string indexes](../../tests/test_rust_dos_string_index.py).
The decoder uses the full ESI or EDI and, on a repeat, the full ECX.
Without REP, the instruction leaves ECX unchanged.
Inspect `address_bits: 32` on each reported operand. Indexes, their final
values and the full possible ranges still need to fit the checked
64 KiB DOS segments. This case excludes segment overrides, overlapping
operands, execute layers and debugger-assisted REP restarts.

For dwords the operand-size prefix can precede or follow REP. Supported repeats are
REP on MOVS, LODS and STOS and REPE or REPNE on CMPS and SCAS. A zero
count advances IP without matching any data. Operands must stay within
the configured byte limit. They cannot wrap an index, overwrite the
instruction or overlap in a copy. The adapter reads the candidate
ranges while paused. For comparisons it predicts the first terminating
element and checks the final count, flags and indices. Only the traversed
range can match. Select one view for all checked points in the session.

| View | Where a repeated instruction can stop |
| --- | --- |
| `instruction` | After the [complete native instruction](../../tests/test_rust_dos_repeated.py). No register edits. |
| `layered` | After a complete native instruction or a checked paused substitution with an active layer. |
| `dosbox-rep` | After groups of four elements, with a final STOSB group of up to five. This models the tested normal core's usual limit. DOSBox-X can also stop earlier when its CPU slice ends. |
| `rep-element` | After each visited element. Use this for a narrower watch or to compare a variable DOSBox-X sequence. |
| `rep-boundary` | Between visits at requested remaining CX values. Other repeated operations run to completion. |

All three partial views report `timing_reproduced: false` on the
breakpoint, run and step results and individual restarts. Matching CX,
memory and registers at a stop cannot establish identical guest time or
interrupt scheduling. For a variable sequence, check `rep-element`
states against observed stops in order before comparing group sizes.

The [partial views](../../tests/test_rust_dos_rep_restart.py) predict
the full access first. When another group is needed, the adapter limits
CX while paused, checks the native fetch and the resulting bytes, flags
and registers, then restores the remaining count and original IP. It
refuses to overwrite the restart instruction and closes the guest if a
temporary edit is uncertain. Inspect `rep_restarts` for all such edits,
including groups that did not hit a point. A restart consumes one
native step and changes the timing of execution. It does not reproduce
interrupt scheduling. A final group with no restart runs normally.

For the [five-byte copy example](../../tests/test_rust_dos_interfaces.py)
at project address 1000:0109, the following breakpoint splits the copy
after the first three bytes. The second run finishes the remaining two.

```jsonl
{"id":21,"method":"debug-breakpoint","params":{"run":"RUN","address":"1000:0148","access":"w","length":5,"view":"rep-boundary","rep_boundaries":[{"address":"1000:0109","remaining_cx":2}]}}
{"id":22,"method":"debug-run","params":{"run":"RUN","timeout_ms":10000}}
{"id":23,"method":"debug-run","params":{"run":"RUN","timeout_ms":10000}}
```

Give the first point up to 128 address and count pairs. Other points in
this view inherit the plan. Each address must be an analyzed, byte-verified
REP instruction. A requested count only splits an operation if at least
one more element would be visited. Early comparisons still terminate
normally. A saved experiment retains these boundaries. They can reproduce
a previously observed DOSBox-X sequence with assistance. They do not
predict where a new DOSBox-X run will exhaust its CPU slice.

The mixed COM test compares IP, AX, BX, CX, DX, SI, DI, SP and 64 bytes of
RAM. The four-element view exposes 14 stops in both Rust-DOS environments.
The single-element view exposes 20. The test requires every reference
stop to match a state in order, including any shorter CPU slices.

For a copy, `stop_reason.data_accesses` contains both the read and the
write in instruction order. `matched_operand_indices` maps each breakpoint
ID to its matching entries. `data_access` selects the first operand matched
by the earliest registered point that fired. Ranges are in ascending memory
order even when the direction flag is set. There is no hardware bus trace.

An unsupported operation such as a locked instruction or a 32-bit far transfer ends the search
without stepping that instruction. `instruction_budget` means no match
within the checked interval. Use `debug-run` or `debug-step` while these
points are installed. Remove checked points before unrestricted resume,
native controls, tracing or layer changes.

## Layers, hooks and experiments

- `debug-layer-patch` and `debug-layer-stack` guard the expected RAM image
  and preserve stack order. Each physical range uses compare-and-replace.
  A transition across multiple ranges is not atomic. Uncertain writes cause
  teardown. If a guest overwrites an active layer, capture the changed bytes
  before clearing with `active: []` and `conflict: "keep_changed"`.
- `debug-code` and `debug-capture-code` distinguish the RAM and execute
  views. With an execute layer, Rust-DOS uses **paused substitution** for
  supported instructions. It evaluates the effective opcode while reading
  ordinary RAM as data, even for [a copy of the instruction's own bytes](../../tests/test_rust_dos_overlay_data.py).
  Data operands must fit inside the mapped image. Stores use checked RAM
  edits and cannot overwrite the current code or an active layer. Checked
  [segment sources](../../tests/test_rust_dos_overlay_operands.py) include
  unprefixed word MOV and PUSH from CS, DS, ES, SS, FS or GS. Segment
  loads and writes under a native watch are refused. Undefined flag bits
  are preserved and reported by mask. Replacement opcodes stay out of RAM.
  A substituted instruction consumes
  no native cycles or instruction count. Check `substitutions`, `native_steps`
  and `native_fetch_overlay: false` in the result.
  For substituted strings the 256-byte limit covers the full potential
  range of each operand, even if a comparison would finish early.
  A completed substitution verifies that the guest clock and native
  instruction count stayed fixed. It cannot reproduce native timing.
- Use `view: "layered"` on **all** checked breakpoints to combine RAM or
  execute layers with reads, writes or execution targets. A substituted
  access reports `native_fetch: false`. Inspect `guest_ram_bytes_written`
  for data changes. Choose the layer stack before arming an execution
  point and remove the point before changing that stack.
  A [paired word example](../../tests/test_rust_dos_layered_words.py)
  watches only the high byte. It still detects the access when just
  the low byte changes or the entire word retains its value.
- While execute layers are active, use bounded runs or steps. Each call
  processes at most 128 transitions per uninterrupted interval. An unknown
  replacement is refused. Changed underlying bytes produce `layer_conflict`.
  Clear execute layers before native tracing, unrestricted resume or rewind.
- For a [mixed recording](../../tests/test_rust_dos_layer_trace.py), use
  `debug-trace` with `view: "layered"` and a count of 1–128. Start at
  a quiet pause without breakpoints or hooks. The `layer-trace` artifact
  records effective instructions and underlying bytes. Each event marks
  `native_fetch` and gives the pre-transition registers and any changes.
  Use the artifact IDs in `metadata.native_traces` for event search.
  Each is a separately verified contiguous native run. A substitution
  breaks that sequence and cannot supply a native branch edge.
- `debug-hook` handles execution breakpoints and value-change watches through
  paused RPC calls. Actions switch layers, redirect the PC or make checked
  register edits. Use `stop_on_hook: true` to inspect the result before
  resuming. A hook cannot claim an existing operator point. Screenshot
  hooks can temporarily suspend selected layers and require a fresh draw.

  To inspect a redirect in a [saved script on either DOS debugger](../../tests/test_rust_dos_portable_hook.py),
  use `{"op":"run","stop_on_hook":true,"expect":"hook"}`. Compare
  `stop.causing_instruction` with `stop.resume_pc`. An execution hook
  records the original breakpoint and can leave the guest paused at
  a different instruction. Consult `hook_hits` for each action and
  read the current registers before continuing. A missing readback
  leaves the resume PC unknown.
- `debug-save-experiment`, `debug-restore-experiment` and
  `debug-compare-experiment` combine a checkpoint with native controls,
  hook hit counts, an optional script and aligned observations. The
  [experiment tests](../../tests/test_rust_dos_experiments.py) include
  control reconstruction, stale-layer refusal and recovery after failure.
  A checkpoint alone clears checked points. Experiments can rebuild an
  isolated set with new IDs. Use `$controls.breakpoints.OLD_ID.breakpoint_id`
  in a saved script and compare with `layers: []`. Comparisons include
  the checked target, operands and restart counts. A changed registration
  ID or transport sequence alone does not count as a guest difference.
  For `view: "before-last"`, the [trial comparison](../../tests/test_rust_dos_trace_comparison.py)
  also considers the pending register snapshot. It can identify a
  transient AX difference even if the next instruction clears AX in both
  runs. This observation remains outside the native event-search prefix.

## Checkpoints and branches

Release held keys and buttons and drain pending input before
`debug-save-anchor-stone` or `debug-save-state`. Use `debug-load-anchor-stone`
or `debug-load-state` with the same project version, executable, runtime
profile and game directory. Restore clears breakpoints, watches, input
leases, outstanding operation IDs and previous RAM capture identities.
The adapter re-arms DOS exit tracking. Reinstall other stops.

New checkpoints include a [layer checksum](../../tests/test_rust_dos_layer_binding.py)
over the native state digest and the ordered layer IDs and definition
hashes. This detects inconsistencies before dispatch. It does not
authenticate a checkpoint. The load receipt reports `layer_binding`
as `matched` or `legacy-unbound`. For an older save with active layers,
use `debug-load-state` with `expected_layers` set to an independently
recorded array of IDs in activation order. A saved experiment supplies
its own recorded order. Older saves without active layers do not need it.

[Protected-mode saves](../../tests/test_rust_dos_protected_checkpoints.py)
also bind the observed CPU and system registers to the native digest.
The loader checks full EIP, CS and segment caches, descriptor tables,
control registers, paging state, guest clock and instruction count.
Inspect `protected_cpu_readback`. A match reports `matched`. A legacy
payload lacking comparable metadata reports `legacy-unverified`.
The binding checks consistency. Removing all new metadata can make
an edited checkpoint indistinguishable from a legacy one.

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

Require `matched` and `exact_stop` before acting. Release armed breakpoints
and watches. After removing a point, the same paused PC can seed a new
search even if the native stop still names that point. An optional
`action` can queue one `keyboard.press` or `click`
after an initial miss. The collector records dispatch separately from guest
consumption. An initial match or zero budget sends nothing. An interrupt
can invalidate the predicted fetch and end the interval early.
The stored `trace-until` artifact describes observed stops. Use a separate
`debug-trace` for offline fetch searches.

On DOSBox-X a [released execution point](../../tests/test_rust_dos_portable_route.py)
can remain visible in `last_stop`. An immediate trace can start there
after confirming the session, successful deletion, stopped revision,
breakpoint inventory and PC. Check `released_breakpoint_id`. A different
or still-armed point retains its normal stop behavior.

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

## CPU deltas, draws and actions

- `debug-delta-start` takes one recovery checkpoint and a set of explicit
  RAM ranges. Recording observes registers and those bytes between native
  steps. A partial rewind leaves devices and disk outside its scope and
  freezes execution by default. Use `debug-delta-recover` or a verified
  full checkpoint load before resuming. An explicit experimental policy
  can permit a mixed-state branch. See [the recovery tests](../../tests/test_rust_dos_deltas.py).
- In deterministic mode `debug-frame-advance` defaults to 1 guest ms per
  sample, up to 640 samples per draw. A successful advance observes exactly one
  increment of `activity.frames_drawn`. The measured pause can be later
  than the draw. Inspect `draw_observation` for the last unchanged and
  first changed guest times and `input_drain_ns` for any later wait.
  `first_observed` records the first changed sample's RGB digest, geometry,
  CPU position, input receipts and clocks. The outer frame fields describe
  the final pause after draining queued input. The pixels can differ even
  with the same draw count. Neither pause locates the renderer callback.
  Unchanged refreshes may not count. The
  [timeline tests](../../tests/test_rust_dos_timeline.py) cover full and
  delta storage, native restoration, replay and export. A recorded draw
  accepts at most one paired key press and release. Held keys must be
  released before a checkpoint. Later draws poll pending delivery IDs
  without repeating the input. Check `inputs[].follow_up` and
  `inputs[].delivered_ns`. Rewind reports outstanding IDs as
  `unconfirmed_input_ops` and discards them. A complete restore with an
  image verifies dimensions, video mode and the frame hash.
- To export the [earlier image](../../tests/test_rust_dos_draw_images.py),
  request `debug-timeline-image` or the script operation `timeline-image`
  with `observation: "first_observed"`. Check
  `native_frame.first_observed.image_retained` or
  `timeline.points[].first_image_retained`. The initial point has no
  observed draw. Both images share `max_image_bytes`. Identical images
  share one PNG. The default `checkpoint` image shows the later pause
  after pending input drains. Only the checkpoint state can be restored.
  A [refused start with queued input](../../tests/test_rust_dos_draw_interrupts.py)
  keeps the old history so you can finish the advance or rewind.
- To narrow the interval around a draw, pass `"sampling":"step"` to
  `debug-frame-advance` or `debug-timeline-advance`. The
  [step sampler](../../tests/test_rust_dos_draw_steps.py) checks both
  stops around a single draw increment. In `draw_observation`, compare
  `previous_stop` and `first_stop` for registers, PC, guest time and
  instruction counter. During REP STOSW the PC can stay fixed while CX
  and DI change. Instruction completion remains unknown. This mode
  defaults to 256 native steps per draw. Set `max_steps` from 1 through
  4096 and use a host timeout that covers all requested draws. A missed
  draw or an intervening breakpoint stops the request. With the default
  `"sampling":"guest-ms"`, omit `max_steps`.
- Runtime observations, input macros, movement, proofs, workflow and text
  actions share the DOS interfaces. Explicit RAM bindings expire on
  restore and refuse manual edits under active layers. See
  [protected guests](#inspect-a-protected-mode-guest) for address limits.
  In real and V86 modes, a list of adjacent typed fields can share
  one confirmed runtime read. This requires the same linear binding
  reference throughout, ascending offsets with no gaps or overlap,
  an observed RAM context and paging off. For example, consecutive
  one-byte fields for a position and a room produce one journal
  read and two named captures. A later poll reads them again.
  Check `complete` before using values. A failed grouped request
  keeps a diagnostic for each field and does not retry on another
  stop. Mixed observations and nonadjacent fields keep their
  [individual read behavior](../../tests/test_rust_dos_runtime_batch.py).
  Fair play locks spatial actions to physical input.
  See [movement](../../tests/test_rust_dos_actions.py) and
  [spatial policies](../../tests/test_rust_dos_actions_spatial.py).
- `debug-desqview-observe` reads an authored helper report. Its absence
  case has been tested. An installed DESQview environment remains unverified.

## Run the checks

```sh
RUST_DOS_BIN=/path/to/rust-dos FDISBULL_DOSBOX=/path/to/dosbox-layers \
  python3 -m pytest -q tests/test_rust_dos*.py
```

Set `FDISBULL_TEST_RUST_DOS_VIEWER=1` to include the optional local window
test. Without `RUST_DOS_BIN` the native cases skip. The optional comparison
requires both executables. Local HTTP fixtures cover protocol, deadlines
and failure handling. Native tests include three repository games.
Set `FDISBULL_AS` and `FDISBULL_LD` to a matching GNU x86 assembler and
linker to include the optional paged `PMMOUSE.COM` checks. Some GNU PE
toolchains also need `FDISBULL_OBJCOPY`. The two-frame test runs with
its own authored guest without an external assembler.

| Program | Observed behavior |
| --- | --- |
| [Five Dice](../../tests/test_rust_dos_five_dice.py) | Three turns, score checked against dice, normal exit |
| [Five Dice saved script](../../tests/test_rust_dos_portable_dice.py) | Identical commands on DOSBox-X, Rust-DOS V86 and real mode. Twelve 18-byte observations include a rejected fourth roll, scores 29/12/0, total 41 and a separate exit check |
| [Tic-Tac-Toe](../../tests/test_rust_dos_game_route.py) | Reopened saved script, occupied square refused, 1–0 win repeated after restore |
| [Tic-Tac-Toe branches](../../tests/test_rust_dos_portable_tictactoe.py) | One 155-step script, four parser paths, 21 board observations and three endings from the same saved position. A fresh process reopens each backend's own save |
| [Snake](../../tests/test_rust_dos_snake.py) | Growth, turn, wall collision, reset and exit in an MZ game |
| [Snake saved script](../../tests/test_rust_dos_portable_snake.py) | Same keyboard and mouse actions, 36 game bytes and 600 tile centers at eight stops. Compare exact VGA bytes and six high bits per RGB channel independently. Separate DOS exit check |

The [two-backend test](../../tests/test_rust_dos_comparison.py) runs the
same 27 script steps on DOSBox and deterministic Rust-DOS and compares
six board snapshots and the final score record. That comparison covers
only this route. Timing, audio and general graphics fidelity still need
separate validation.

The [paired MZ regression](../../tests/test_rust_dos_differential.py)
checks matching PC, EAX, BX and RAM after layer changes, a register hook,
an immediate substitution, a read, a same-value write and a rewind branch.
The native value-change watch misses the unchanged write. Instruction mode
matches the DOSBox-X stop for this program. A [second paired program](../../tests/test_rust_dos_branches.py)
follows a counted loop and local jumps. It compares five successive stops
through a store, compare, add, unchanged AND and increment. The indirect
transfer program checks ten successive stops including unchanged stores,
memory and register calls, returns and a jump through a table. Additional
paired programs compare seven stack stops, forward and backward copies,
fills and conditional scans. The
[route checks](../../tests/test_rust_dos_interfaces.py) verify shared
keywords separately from native behavior. The
[Snake route](../../tests/test_rust_dos_game_access.py) checks nine writes
through movement, growth, scoring and food placement. The
[Five Dice route](../../tests/test_rust_dos_game_transition.py) checks
eleven seed, die and roll-count updates before scoring the hand.
General data-access coverage, native instruction-fetch overlays,
exact renderer stops and a native fast-forward toggle remain open.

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
