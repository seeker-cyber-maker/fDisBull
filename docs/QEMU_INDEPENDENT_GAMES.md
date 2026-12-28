# Original DOS games with QEMU alone

The `real-game-qemu-only` selection in [the work plan](DOS_QEMU_PARITY_WORK.json)
is a separate run from `real-game-paired`. It uses the original freeware
programs from `fixtures/freeware-games`. No DOSBox-X installation is required
for this selection. The product default remains DOSBox-X.

The QEMU-only client uses shared debugger errors from
`fdisbull.debug_errors`. The original names remain available from
`fdisbull.dosbox_rpc`. The offline exercise checks that the native DOS
path completes with `dosbox_transport_loaded=false`. The separate
`dosbox-qemu` profile still runs DOSBox-X inside Linux. Prepare that
guest from the same package as the client so its broker and shared
error module match the recorded hashes.

## Select the reference for a paired cold game

For `real-game-paired` and `fallback-paired`, point `FDISBULL_DOSBOX` at
the combined layers build with guest-stack console recovery and cold
process identity. Apply the inherited `dosbox-direct-restore` requirements
in the work plan. Both selections start with the
[console idle return checks](../tests/test_dosbox_console_wait_native.py).
They exercise the selected executable and its own fresh saves before
starting a game. The flags alone cannot establish that behavior.

The [console wait notes](../native/dosbox-console-wait/README.md) explain
why an older reference can load the 80-column board correctly and switch
to 40 columns on the winning move. Keep the full 80-column comparison.
Do not load a state produced by a different build. The separate Snake
RPC comparison continues to exercise both reference profiles.

## Check FreeDOS without a game

Use `fdisbull capabilities` to find `debug.qemu-dos`. This is a catalog.
Run the installed doctor for evidence about a particular build. The core
check uses an authored boot sector. To also check DOS file continuation,
select a prepared minimal FreeDOS component, the mtools executable named
`mcopy`, and a matching `qemu-img` together. Choose a QEMU build with
the native DOS checkpoint extension. Run under the host's normal VM
procedure and select a new private output directory.

```sh
fdisbull doctor --backend qemu-dos \
  --executable "$FDISBULL_QEMU_DOS" --qemu-transport pipe \
  --qemu-firmware "$FDISBULL_QEMU_DOS_FIRMWARE" \
  --freedos-runtime "$FDISBULL_FREEDOS_RUNTIME" \
  --dos-mcopy "$FDISBULL_QEMU_DOS_MCOPY" \
  --qemu-checkpoint-tool "$FDISBULL_QEMU_IMG" \
  --output /private/freedos-check
```

QEMU can defer a boot clock notification for one host second after the CPU
stops. On a supported pipe transport, the FreeDOS doctor collects the pending
event batch with a single stopped status call. On other transports only
this diagnostic waits 1.1 host seconds before reading status. It checks the
same owner, process lifetime and registers across the observation. See
`freedos.boot_observation` for the wait, event count and session revisions.
A change during a strict register or memory read still fails the check.
The diagnostic never repeats a failed guest action.

The installed [106-byte program](../src/fdisbull/dos_guest/qemu_doctor.asm)
opens an authored file containing `ABCD`. After reading `AB`, the doctor
saves a full project checkpoint. It observes the second read and return,
closes the project, moves the original temporary directory out of reach,
reopens the project and restores from the recorded generation. The guest
reads `CD` from the same open handle without a seek or another open.

Require a passing receipt, `guest_os_validation="passed"`,
`native_state_restored=true`, and identical `freedos.original` and
`freedos.restored` records. Both have `buffer_hex="41424344"` and
`exit_code=37`. Check four reaped processes and no forced cleanup. One
process runs the core check. Three run the original DOS program, reopened
workspace and restored VM. The output retains the receipt, core trace and
optional core PNG. The private databases, object stores and disk state
are temporary. A failed guest check keeps a failed result even if the core
check passed. The doctor never tries DOSBox-X.

Without those three explicit inputs the core check still reports
`guest_os_validation="not_run"`. Supplying only part of the group fails
before launch. The guest check leaves arbitrary programs, vendor drivers,
timing parity and release qualification open.

## Inputs and launch

Use the source checkout for tests and fixtures. Install the package and its
test dependencies into the selected interpreter. Select the same native
QEMU virtual-clock build and compatible firmware for all the cases.

| Environment variable | Required local input |
| --- | --- |
| `FDISBULL_QEMU_DOS` | Executable QEMU with the required virtual time, keyboard and checkpoint features |
| `FDISBULL_QEMU_DOS_FIRMWARE` | Matching PC firmware directory |
| `FDISBULL_QEMU_DOS_BOOT_IMAGE` | Pinned FreeDOS baseline with kernel and shell |
| `FDISBULL_QEMU_DOS_MCOPY` | Path to the mtools command named `mcopy` |
| `FDISBULL_QEMU_IMG` | Executable `qemu-img` for checkpoint creation and restore |
| `FDISBULL_FREEDOS_RUNTIME` | Prepared FreeDOS component for the directory-backed Snake project |

Run from the repository root under the host's normal VM launch procedure.
Use a fresh private directory for temporary disks, projects and the
optional JUnit report. This selects the checked-in test arguments verbatim.

```sh
python - <<'PY'
import json
import subprocess
import sys
from pathlib import Path

plan = json.loads(Path("docs/DOS_QEMU_PARITY_WORK.json").read_text())
job = plan["test_sets"]["real-game-qemu-only"]
args = [sys.executable, *job["argv"][1:]]
subprocess.run(args, check=True)
PY
```

The opt-in `--require-qemu-games` flag removes DOSBox selectors from each
case, enables mandatory DOS runtime inputs and observes direct subprocess
launches in the pytest process. Each case must launch its chosen QEMU
machine and finish with every observed VM reaped. A direct DOSBox launch
fails this check. This observes the test driver's launches and leaves
the user's installed runtimes untouched. It does not trace arbitrary
descendants. For the separate paired set keep `--require-native` and
supply the reference runtime.

## What to check

* Tic-Tac-Toe covers a fresh full round, a checkpoint at a guest instruction,
  a cold text replay, reset and exit. There is also a separate assisted
  RAM-edit case. Saved macros, waits and scene scripts verify the public
  workflows and reject stale targets after restore. The checkpoint script
  runs with both the implicit 10 ms and a declared 100 ms workflow interval.
  Each route retains a 750 ms guest allowance and an 8 s host deadline per
  action. See [workflow polling](QEMU_WORKFLOW_GATES.md#workflow-polling).
* Five Dice checks the original seed, every recorded die and score change
  through seven physical commands, and the final scorecard. The fixed
  sequence totals 37 and ends with RNG seed 51464.
* Snake uses the original nested MZ directory launch. Check the initial VGA
  pixels, growth after four manual ticks, queued turn, reset, running clock,
  pause stability and return to text mode before exit.
* The separate Snake keyboard case launches the same MZ from a prepared
  floppy. It first [reads the BIOS clock](QEMU_PAIRED_DOS_STEPS.md#reading-the-bios-tick-count)
  and checks the game's stored low tick word. It then saves a delivered
  Up arrow at the original INT 16h status
  instruction (module offset 0365h) and reopens the project on a new
  QEMU process. There is no second Up press. The [step-over check](QEMU_PAIRED_DOS_STEPS.md#checking-for-a-key-without-reading-it)
  compares the queued BIOS word with the poll at 0367h and the ordinary
  read at 0370h. Each arrow must increment the program's key counter
  once. Pressing N after Up, Left, Down and Right moves the head from
  cell 308 through 278, 277 and 307 back to 308. Each new redraw is
  preceded by a guest poll. Setting a breakpoint at the current redraw
  address alone can stop immediately, before any input is dispatched.

These are source-assisted observations of selected program states. The two
game comparisons reuse the same per-engine assertions as the paired tests.
Inspect `game_state_count`, `game_states_sha256`, `game_exit_code` and
`qemu_game_machines_reaped` in a JUnit run with legacy property support.
Keep timing, audio, wider game compatibility and any default switch under
their existing review gates.

## Keep a game open across Z actions

Use `z-controller --backend qemu-dos` to launch an original COM or MZ
once and reload a trusted local Python action file between requests. Set
`ACTIONS = {}` in that file to use only the built-in verbs. For a prepared
FreeDOS floppy with a working FDAUTO.BAT, run

```sh
fdisbull z-controller /private/work/analysis.fdb \
  --backend qemu-dos --game-dir /private/work/game \
  --actions /private/work/actions.py \
  --executable "$FDISBULL_QEMU_DOS" \
  --dos-boot-image "$FDISBULL_QEMU_DOS_BOOT_IMAGE" \
  --dos-mcopy "$FDISBULL_QEMU_DOS_MCOPY" \
  --qemu-firmware "$FDISBULL_QEMU_DOS_FIRMWARE" \
  --qemu-checkpoint-tool "$FDISBULL_QEMU_IMG"
```

The game directory must contain the exact executable selected by the
project. For a private directory launch, replace `--dos-boot-image` and
its value with `--dos-directory /private/work/tree` and
`--freedos-runtime "$FDISBULL_FREEDOS_RUNTIME"`. Point `--game-dir`
at the program's directory in that tree. Use an explicit QEMU build with
the virtual clock and physical input extensions. A matching `qemu-img`
and full DOS checkpoint support enable save slots.

After the ready message, send one JSON object per line. Check each reply
before continuing. The following example places one mark in ATTT, then
restores the initial board.

```jsonl
{"verb":"list"}
{"verb":"run","params":{"guest_ms":750}}
{"verb":"session-save","params":{"slot":"blank"}}
{"verb":"session-press","params":{"key":"q"}}
{"verb":"session-keyboard"}
{"verb":"run","params":{"guest_ms":750}}
{"verb":"session-keyboard"}
{"verb":"frame","params":{"output":"first.png"}}
{"verb":"session-restore","params":{"slot":"blank"}}
{"verb":"close"}
```

- `session-press` arms one physical chord. A later `run` reports
  `input_delivery` and the elapsed virtual time. A dispatched chord
  still needs an observation from the guest, such as a changed board.
- Each run uses the [DOS debugger timer](DOS_QEMU_TIMING.md#run-a-dos-guest-for-a-measured-interval)
  for 1–60,000 virtual milliseconds. The host timeout is a separate
  limit. The controller records the portable `fast_forward`
  preference. The QEMU virtual clock governs execution and does not
  promise wall-clock pacing.
- Inspect `interrupted_run` and `session-keyboard` after a competing stop.
  If a cancelled press has `requires_resolution`, request
  `{"verb":"session-release","params":{"key":"q"}}` with the observed
  key and any original `modifiers`. This direct command drops unsent
  edges and queues releases only for keys still held by that chord.
  Continue separately when ready. Never resend the make automatically.
- A slot belongs to this controller. A successful restore verifies the
  artifact and replaces the guest with its own private disk, giving it
  a new session ID. The project run stays the same. Host files and
  Python action state are left alone. Reacquire live observations.
- `list` describes the supported read calls and unavailable verbs.
  Coordinate clicks require the separate profile below. Native calls
  and serializer operations remain unavailable on this backend.
  A local action module runs as trusted Python.

The `z-controller-native` selection checks a reloaded ATTT action, the
Snake MZ in a nested directory, interruption during a queued task, and
a DOS exit. Set `NASM` to the assembler executable before starting this
selection. It also builds an original DOS loop to check interval sampling,
guest timer progress and competing stops. The `z-controller-paired` selection shares the same BANDS
recipe between DOSBox-X and QEMU. Each engine produces and restores its
own checkpoint. The test compares both saved 320×200 frames in six-bit
RGB and checks the guest's stored character and input count.

### Sample a running DOS program

With a stopped real-mode QEMU DOS session using the virtual clock, send

```json
{"verb":"sample-contexts","params":{"probes":3,"guest_ms":2,"timeout_ms":5000}}
```

Read the initial observation, then compare consecutive `guest_ns` values.
This command advances the guest. It takes 1–64 intervals of 1–100 virtual
milliseconds each under one host deadline of 1–60,000 milliseconds. The
optional `linear_bytes` value of 1–64 probes the numeric IP as a linear
address. It ignores CS, so these bytes cannot identify the executing
instruction. Leave it at zero to skip the read.

Only a verified startup, step or ordinary timer stop allows sampling to
begin. A breakpoint, data watchpoint, hook, DOS return, unknown stop or
pending input prevents another interval. Check `status`, `stop` and
`errors` before taking any further action. A saved action or queued task
returns `SamplingInterrupted` with the samples collected so far. After
restoring a slot, a new session may report an unknown stop. Inspect the
guest before explicitly running it again. A diagnostic `unverified_stop`
from failed timer cleanup does not authorize a retry.

### Click a DOS source frame

For a mode 13h game, supply a prepared floppy that loads the supported
CuteMouse 2.1b4 driver and add `--qemu-retrace precise` to the QEMU
controller command. Check `list` for the available controls. The driver,
current clip range, and VGA configuration are checked in the live guest.
Other controller profiles keep their existing click behavior.

After the guest has reached graphics mode, request a fresh source frame.
`start` arms observation, `advance` runs the guest, and `observe` reads
the stopped result. Check `advance_completed` and a 320×200 frame before
issuing the last request. The example selects Snake's single-step control.

```jsonl
{"verb":"session-raster","params":{"op":"start"}}
{"verb":"session-raster","params":{"op":"advance"}}
{"verb":"session-raster","params":{"op":"observe"}}
{"verb":"session-click","params":{"cell_grid":[320,200],"x":144,"y":152,"delivery":"observed-int33","button":"left","hold_ms":120,"timeout_ms":30000}}
```

`session-click` with this explicit delivery mode runs the guest during
motion, press, hold and release. It retains a marked copy of the exact
pre-click frame. Use center placement and a grid that divides the source
raster into whole cells. The selected driver reports two horizontal
units per source pixel. Check the game's response separately.

A redraw can invalidate the source frame during a successful guest
action. In that case the controller reports `unconfirmed_click` and
stops the recipe. Inspect its `next_action`. Only for
`release_owned_button`, request the matching button release once.

```jsonl
{"verb":"session-release","params":{"button":"left"}}
{"verb":"run","params":{"guest_ms":300}}
```

A release queues the button-up edge. It never sends another press.
Read the guest state after the run and use a fresh source stream if the
previous one was invalidated. Use
`{"verb":"session-raster","params":{"op":"stop"}}` to stop an active
stream. See [the redraw check](DOS_QEMU_TIMING.md#recover-after-an-application-redraw)
for the separate driver and Snake observations.

## Restart the installed client

Select `consumer-qemu-native` from the same plan for the core doctor, two
local DOS endpoint cases and the Tic-Tac-Toe CLI restart. Set
`FDISBULL_REQUIRE_IDA_QEMU_DOS=1` and `FDISBULL_REQUIRE_QEMU_DOS_OS=1` in
the test process. Keep the QEMU, firmware, boot, mcopy and image-tool
inputs above. This selection uses no DOSBox reference and needs no desktop
IDA installation. Run it separately from `--require-qemu-games`. The
restart test's two foreground servers each own their guest processes.

For an installed check, use matching core and player wheels in a new venv
without system site packages. Keep tests and fixtures in a private directory
without the source package, unset `PYTHONPATH` and run the interpreter in
isolated mode. Check the installed package files against the wheels. The
[server test](../tests/test_qemu_game_cli_native.py) verifies that the path
reported by each server matches the package used by the test. If the test
is running directly from source, that check proves only source consistency.

The first server queues physical moves through `debug-keyboard-press`,
observes each delivery as the virtual clock advances, saves a full Anchor
Stone after four moves and closes. The second server rejects the old live
run ID, verifies the saved artifact, restores it into a fresh session, wins
on move five, resets and exits normally. The two ended runs are saved
history. They cannot provide a live session after restart.

A successful CLI response may contain a `fdisbull-output-ref-1` marker.
Keep the response ID and read the artifact via `output-read`. Check offsets,
total length, SHA-256 and the ID in the recovered envelope before using it.
Do not repeat a game action because its reply exceeded the inline limit.
The host selection `consumer-delivery-host` covers invalid and incomplete
output. These cases leave the wider offline distribution, remote products
and desktop application behavior open.
