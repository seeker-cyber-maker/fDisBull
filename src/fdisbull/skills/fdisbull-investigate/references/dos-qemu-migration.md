# Native QEMU DOS migration

Use `dos-migration` to inspect the current slices, capability gaps and default
promotion gate. The ledger covers all current DOSBox RPC methods and public
debugger routes plus non-method surfaces. Test references are requirements,
not a claim those tests ran.

**Experimental local candidate only.** New COM/MZ launches without a backend
select `qemu-dos` with pipe transport. This does not change published builds.
Only the reviewed direct QEMU executable for macOS or Linux is accepted.
Missing or mismatched inputs stop the launch. There is no automatic fallback.

A matching candidate installation reports `status=qualified` and zero open
operations or campaigns. The gate checks all 145 operations and seven
campaigns across the application, core and Player. This permits local review
only. DOSBox-X stays available for recovery. For checkpoint timing inspect
`campaign_reviews.cold-restore-and-epoch.timing`. The ordinary clock cut
records cold minus original in either direction. The other three cuts
require exact observed timing.

Set absolute paths in `FDISBULL_QEMU_DOS`, `FDISBULL_QEMU_DOS_MCOPY`,
`FDISBULL_QEMU_DOS_FIRMWARE` and `FDISBULL_FREEDOS_RUNTIME`. With these set,
run `fdisbull debug PROJECT --game-dir GAME`. You may supply `--dos-mcopy`,
`--qemu-firmware` and either `--freedos-runtime` or `--dos-boot-image` directly.
Use `--dos-arguments` for one literal CP437 command tail. Only the implicit
COM/MZ route allows you to omit `--executable`. For DOSBox-X recovery, pass
`--backend dosbox --executable /path/to/dosbox-x`. See the
[dedicated DOS command](formats-and-media.md) for token arguments and CD images.

For a single route use `dos-migration --surface debug-workspace-status --details`
or JSON method `dos-migration` with `{"surface":"debug-workspace-status","details":true}`. The reply includes only the selected surface and its
owning slice. Inventory totals and review gates stay global. Read a retained
unfiltered response using `output-read`.

## Choose the backend explicitly

For a matching POSIX host with a trusted offline client archive, use
`python3 -I client.pyz install NEW_ENV` and
`NEW_ENV/bin/python3 -I client.pyz check`. The optional `exercise` command
needs explicit QEMU tools, firmware, mcopy and a FreeDOS component. It checks
file continuation, BIOS input and full VGA pixels across restore. See the
source guide `docs/QEMU_DOS_OFFLINE.md` and the `offline-client-native` set.
This local check leaves desktop and distribution qualification open.

For native original-game acceptance without a reference emulator, use the
source test set `real-game-qemu-only` and its `--require-qemu-games` flag.
See `docs/QEMU_INDEPENDENT_GAMES.md` in the source checkout for FreeDOS,
firmware and runtime inputs. Keep `real-game-paired` as a separate run
with both runtimes. Only the latter can compare engines.

| Selector | Execution environment |
| --- | --- |
| `dosbox` | Retained patched DOSBox-X; existing COM/MZ project route |
| `dosbox-qemu` | DOSBox-X inside a prepared Linux/QEMU guest |
| `qemu-dos` | Native QEMU PC with a raw disk or original COM/MZ plus a FreeDOS runtime or DOS boot disk |
| `qemu-machine` | Existing generic raw machine and QEMM/DESQview contexts |

Native QEMU currently supplies machine controls, physical/virtual memory,
guarded edits, break/watchpoints, stopped-boundary trace artifacts, stored PNGs
when the QEMU build supports them, and stopped memory snapshot/search/edit/rule
operations. The process slice adds real DOS EXEC loading, verified PSP/source
entry and selected-process exit/TSR observations. Source-bound trace predicates
and persistent event searches cover the initial verified real-mode module.
Explicit owned LE recipes add revalidated protected32 boundaries in a separate
source namespace. Native qualification belongs to exact candidate receipts,
not the contract or host checks alone.

For caller-witnessed RAM state, explicit `fdisbull-scene-2` runtime-memory
manifests support passive `scene_check`/`scene_assert` and bounded `scene_wait`.
The wait has the shared signature
`scene_wait(scene, *, object=None, guest_ms=5000, timeout_ms=5000, slice_ms=100, compact=False)`.
It polls stopped state, advances native virtual time only after a complete
mismatch, and preserves the first debugger/hook/exit or interrupted-input stop
before another predicate read. Initial matches do not execute or dispatch an
armed input plan. Unknown or ambiguous state ends incomplete. One inherited
deadline covers polls, execution and storage; measured `virtual_ns` supplies
elapsed guest time. Inspect the `wait` journal and exact terminal stop in the
persisted observation, or the `SceneError.result` on terminal non-success.

Version-2 workflow and text actions poll a scene-3 keyboard outcome every
10 guest ms by default. A stored object can set `workflow_slice_ms` to an
integer in 1..1000. Larger intervals can miss short effects. Use them only
for a stable outcome such as a board that waits for the next key. Inspect
`action_wait.input_plan.requested_slice_ns` in the private action receipt.
Direct `scene_act` keeps its independent `slice_ms`.

An owned wholly-undelivered fixed input plan uses the generic QEMU wait's
coalesced first slice and must fit with its poll tail inside the guest budget.
Partial/uncertain/retrace/motion plans refuse, and waits do not replay or release
input. Restore invalidates old RAM witnesses. Scripts validate known literals
before prior effects and revalidate resolved values before timeout clamping.
The route bounds polls and full persisted evidence; retrieve a large output
artifact without rerunning the operation. See `docs/QEMU_RUNTIME_SCENES.md` and
the finite `docs/QEMU_SCENE_WAIT_GATE.md` in a source checkout. Frame-backed
scene-1, completed-frame probes, absolute clicks and named actions/navigation
remain open; the route is partial and does not qualify DOSBox retirement.

Owned keyboard and relative PS/2 mouse input, optional native virtual-time batch
scheduling, explicit instruction-count observation and stopped surface/CPU/clock
captures are now available.
Optional native extensions support RAM/fetch layers, hooks and private DOS
process checkpoints with same-project cold restore. Instrumented checkpoints
preserve virtual time, retained audio/display windows and precise retrace under
fresh owner tokens; inspect `docs/DOS_QEMU_MIGRATION.md` in a source checkout
for the checkpoint contract. Protected/V86 ownership can include observed
remapped RAM under the native task-context extension, with the selected PC in
the verified module. A stopped cooperating monitor may bind its explicit
`FDBTASK1` RAM anchor using `debug-dos-task-bind` and observe it using
`debug-dos-task-observe`; the lifetime combines monitor UUID, cookie,
incarnation and the DOS process nonce. Architectural CR3/TR observations alone
do not identify a software task. An authored two-task V86 witness covers a
cold restore and A → B → A with active layers and task-scoped hooks. Ordinary
physical layer effects are shared by aliases. A separate experimental
`debug-dos-task-switching`, `debug-dos-task-register`,
`debug-dos-task-layer-patch`, `debug-dos-task-layers`, `debug-dos-task-memory`
and `debug-dos-task-retire` interface targets isolated CPU RAM/fetch views for
cooperating tasks even when they share a physical page. The guest monitor
publishes an even anchor and commits it with OUTW `0xf1db`, `0x4446`; it still
owns task scheduling. GDB/QMP debugger and device access use base RAM. The
local native build and authored same-page A → B → A → B → A checkpoint witness
passed, including separate-process restore, shared hooks, virtual clock and
precise retrace. See the source migration guide for page limits, tombstones and admission
boundaries. This is not vendor QEMM/DESQview compatibility or general DPMI
qualification. A separate experimental native cooperative scheduler adds
`debug-dos-task-scheduler`, `debug-dos-task-fork`, `debug-dos-task-context`,
`debug-dos-task-runnable`, `debug-dos-task-scheduler-observe` and
`debug-dos-task-scheduler-disable`. It targets registered task-private views and
forks within one verified DOS source/allocation: guest INT 60h yields and INT
62h blocks while the native engine selects runnable tasks and retains CPU and
interrupt-frame state. An authored local V86 witness passed cooperative
task switching and separate-process cold restore with distinct CPU/x87 states,
private views and a dormant protected-mode interrupt frame; per-task x87
rounding of 1.5 to 1 and 2 and guest watchpoints with matching DR7 controls but
different DR0 addresses also survived switching and cold restore. It exercised
single-step yield, idle and guest DOS exit. Its instrumented audio window had
zero frames and zero dropped frames, establishing observer state and token
rotation only, with no PCM or audible playback evidence. These are bounded
results: general interrupt preemption and vendor compatibility do not follow
from this cooperative interface. A separate opt-in
`debug-dos-task-preemption` extension has bounded local authored PIT/PIC IRQ0
and i8042 IRQ1 evidence, including guest EOI, task-owned frames, quantum-three
cold restore and IF/PIC-mask deferral. Chained STI/MOV SS delivery may occur
after MOV SS or its next instruction; isolated MOV SS with an already-pending
IRQ remains unqualified. A combined virtual-clock/precise-retrace/audio IRQ
checkpoint profile passed locally with observer state and token rotation at
pre- and post-EOI cold restore. Both windows had zero frames and zero drops,
so there is no PCM or audible-playback evidence. No vendor multitasker or
general IRQ-timing parity follows. API 3 adds slave PIC IRQs 8–15 as well as
direct master IRQs other than cascade IRQ2, tracking nested frame ownership and
slave-before-master EOI obligations. Locally passed authored RTC IRQ8/nested
keyboard IRQ1 witnesses cover cold restore before EOI and after slave EOI,
including an IRQ1-target pending handoff that switches only after the outer
master EOI. Additional real empty IRQ1 entries are serviced and accounted for;
the witness stops after A resumes and does not claim DOS cleanup. API 1
cooperative and API 2 direct master-PIC runtimes remain recognized; unsupported
PIC modes still fail closed. Frame-timed input and
scene parity remain later slices.
Explicit stopped rule ticks are available. `memory_rule_run(rule, *, ticks,
interval_ms=100, timeout_ms=10000)` also admits the explicit QEMU virtual clock:
first tick immediately, subsequent token-bound native intervals under one host
deadline. Each tick rechecks identity and mapping, reads fresh values, performs
a guarded write and journals its result. A hook is dispatched once and stops
the interval; any nonordinary stop ends without another tick or replay.

Native snapshots offer `base`, `ram` and inspection-only `execute` views. A
base-view caller label is not native task identity. Active layers or native
task bindings require an explicit RAM view; task-private capture binds the
selected registered task's lifetime, backing, epoch and view generation.
Rule-owned immutable RAM overlays preserve authored RAM/fetch layers. Queued,
held or scheduled input, active clock synchronization or budget, and
caller-owned transactions remain refused. A changed task/view refuses before
another edit. Old rules remain stale after restore; use a fresh capture and
new rule. Ten authored native cases passed locally, including an actual
IRQ-driven A/B private-view and cold-restore witness; 823 host checks passed.
The fresh bounded broader regression passed 1,159 tests across 72 files with
no failures, errors or skips, including the 19 native scheduler and IRQ
preservation cases. The retained actual DOSBox witness passed once. These
results do not qualify generic
`guest_ms`, cycle or real-time scheduling, or promote the formal gates.

## Stopped protected source admission

Start with the [protected LE workflow](execution-event-search.md#stopped-protected-source-admission).
Review the following section on owned bindings and traces before using
continuous tracking or offline replay.

## Checkpoint histories

The first native DOS Histories slice is in progress: `rewind_start`,
`rewind_record`, `rewind` and `rewind_status` use bounded, immutable full
process checkpoints in a persistent branch DAG. The default record steps once;
`advance='capture'` records a manually reached stopped boundary, with the
intervening execution unobserved. A stored manifest and node can select a
cross-session restore. For a stopped admitted `debug` session:

```python
root = debug.rewind_start()
first = debug.rewind_record()                 # one stopped step
old_node = first["node"]
debug.rewind(count=1)
branch = debug.rewind_record()                # old child remains retained
status = debug.rewind_status()                # history artifact and node IDs
manual = debug.rewind_record(count=1, advance="capture")  # stopped boundary
history = manual["history_artifact"]
# In a new stopped session for the same project, source and runtime:
restored = debug2.rewind(history=history, node=old_node)
```

`max_steps` counts all nodes including the root and retained branches (default
16, maximum 128). `max_bytes` counts cumulative checkpoint payloads (default
512 MiB, maximum 1 GiB), with 128 MiB per state. The project-wide 256 MiB
aggregate runtime-artifact cap can bind first. Live QCOW2 growth is measured
separately, not capped by this budget. A manual capture does not observe the
intervening execution.

New full process histories can reopen on another sealed generation of
the same checkpointed DOS workspace. Keep the generation artifact from
`workspace_status()`, the history artifact and the node ID. Start the new
process with `dos_generation` and the same source, DOS path and runtime.
The original directory can be offline. Check `rewind_status(history=...)`
and restore a node explicitly before treating its cursor as live. Confirm
the guest handle position and the generation's file bytes after restore.
On the qualified FreeDOS workspace, call `debug-workspace-status` with
`run` and `include_guest_files: true`. Compare `guest_files.capture_epoch`
to the active DOS process and inspect `cursors`. Duplicates share one row.
A basename alone cannot identify a file. System totals cannot prove a flush.
See [stopped file positions](dos-file-layers.md#inspect-stopped-file-positions).
New full process experiments also admit a sibling generation. Verify
the actual file position and restored source before comparing. After a
comparison require `baseline_restored` and recheck the original endpoint.
A new directory import is a separate base. Earlier histories and trials
still require the original launch image. Host exports are never rewound.

General frame and input parity remains open. See below for native trials
and bounded CPU/RAM undo. Local native witnesses cover ordinary
Python/JSON/script step and rewind, retained IRQ branches and separate-process
restore with task-private RAM/fetch layers and hooks; the dated handoff and
!117 record the exact validation receipt. The four
routes are partial and unqualified.

## Selected native CPU/RAM undo

On a stopped, source-bound QEMU DOS session, use `cpu_delta_start(ranges,
registers=None, max_steps=16, max_bytes=67108864, timeout_ms=60000)` to capture
a full recovery anchor and start a per-live-session projection. Then use
`cpu_delta_record(count=1)`, `cpu_delta_rewind(count=1)`, `cpu_delta_status()`
and `cpu_delta_recover()`. JSON routes are `debug-delta-start`,
`debug-delta-record`, `debug-delta-rewind`, `debug-delta-status` and
`debug-delta-recover`; script operations omit `debug-`. An interrupted,
context-changed or short script record fails before subsequent steps.

```python
debug.cpu_delta_start([{"address": "0x10000", "length": 2}],
                      registers=["rax", "rip"])
debug.cpu_delta_record(count=1)
undo = debug.cpu_delta_rewind(count=1)  # execution is now frozen
debug.cpu_delta_recover()              # full anchor before continuing
```

Ranges are 1–64 nonempty source-address ranges with optional `cs`, at most
65,536 bytes total and uniquely backed by owned RAM. Select from the 16 exposed
GPRs, `rip` and `eflags`; the default selects all. Only arithmetic flag bits
(`0x8d5`) may change; `rsp` cannot change with owned interrupt frames. Control,
segment and FPU registers are outside the projection. The maximum is 128 recorded steps and
256 MiB including anchor and provenance, with 128 MiB per anchor.

Recording requires stable source, mode, task, view, backing and interrupt-frame
ownership; pending hooks and steps starting at active hooks are refused.
Admitted existing layers, hooks and owned input retain their ownership. The
inverse freezes before a guarded RAM-view overlay and register write; uncertain
failure closes the session. The RAM overlay and register batch are sequential,
not one atomic CPU-plus-RAM transaction. `allow_partial_resume=True` is refused.
Restore the full anchor or a trusted full checkpoint or reconstructed
lossless-delta frame point to continue. Histories remain
stored, but the partial edit invalidates their live edge. Unselected RAM and
registers remain current; devices and host files are not rolled back, and a
native step stop does not prove instruction retirement. This is not full-machine
rewind or a resumable partial machine state. Immutable projection artifacts
remain retained, but the live cursor does not reattach after restart.

## Native comparative trials

Use `save_experiment(name, script=..., observations=[...])`,
`restore_experiment(experiment)` and
`compare_experiment(experiment, layers=[...], timeout_ms=60000)` on a stopped,
source-bound QEMU DOS process with full checkpoints. `controls()` inspects
owned controls. Existing JSON routes are `debug-controls`,
`debug-save-experiment`, `debug-restore-experiment` and
`debug-compare-experiment`; offline `debug-experiment-info` and
`debug-experiments` retain inspection after closing the session.

Each arm restores the same full checkpoint and runs the same bounded script.
The explicit ordered `layers` replaces the global stack, or only the saved
selected task's stack when task-private views are enabled. Other tasks retain
their saved stacks. Native-bound candidates must match the captured origin
and task; fresh restore bindings leave original definitions immutable.
Source RAM observations use the selected native RAM view, including private
pages. Script memory reads retain their declared machine address space.

Trial scripts allow step/run/registers/memory/trace/screenshot/capture-surface, assertions and
deletion of restored controls. They exclude input, layer/history mutations,
selected undo and nested restoration. Limits are 128 expanded steps, 64 KiB
combined endpoint/script RAM observations, 1,024 trace boundaries and four
ungridded screenshots. Admission and artifact budgets can bind earlier.

Check `ok` and `baseline_restored` separately. A `ScriptFailure` identifies
the failing arm in `error.trial`. For a failed assertion, `error.step`
contains the original zero-based index, operation, exception type and
message. Earlier reports may have a null step. In that case inspect the
named arm's `error` and its saved `script_report`. An
`IncompleteObservation` lists `incomplete_reasons` when the script returned
success but the requested observations were incomplete. Neither result
can establish equality.

If the final full restore also fails or runs out of time, the first
error remains available and `restore_error` describes the recovery
problem. When recovery alone fails it is the primary `error`. Check the
owner and the saved evidence before choosing a new action. Do not repeat
a script to recover its error message.

Compare only validated captures, preserving source/task/mode/byte identity.
Fresh epochs and rearmed control IDs remain provenance. Incomplete, corrupt,
interrupted or misaligned observations cannot prove equality; a failed
baseline skips the candidate. Final full baseline recovery shares the same
overall deadline; uncertain effects or failed recovery close without retry.
Full/lossless history DAGs and selected-undo artifacts remain retained, with
their live cursors invalidated. A frozen selected inverse first needs explicit
full recovery, which can be `restore_experiment`. Held keys, layers, hooks and
IRQs use the full checkpoint path without input reinjection. No deterministic
replay, full equivalence, completed guest frame or host-file rollback is
claimed. See `docs/DOS_QEMU_MIGRATION.md` and !117 for scope and evidence.

## Native renderer frame histories

A checkpointed FreeDOS workspace can reopen a new frame timeline from
another sealed generation of the same base. Use `timeline_rewind` with
the saved timeline and point before issuing new input. Verify the
private disk and any stopped file cursors independently of the stored
image. Older timeline manifests keep the original disk check.

The `workspace-timeline-native` case checks a Mode 13h program with a
dirty open file in both storage modes. It compares the source raster
and renderer publication with separate pixel expectations. DAC red 16
maps to 65 on the source raster and 64 on the renderer. The corresponding
values for DAC red 32 are 130 and 128. The test also verifies an independent
file branch and a standalone pinned checkpoint.

The next optional native frame-history increment uses a token-bound fence on
the next completed synchronous QEMU renderer publication and a safe CPU stop.
`timeline_start/advance/rewind/status/image/pin/stop` retain full checkpoint/PNG
points and earlier branches; a named timeline/point can restore across sessions.
The root is a paused surface point, not a completed frame. The publication is
not proof of guest drawing completion, VBlank, physical scanout or input
consumption. `completed_guest_frames` stays false.

Complete checkpoints are captured at every point. Retention supports default
`full` or opt-in `delta` with `keyframe_interval=1..128`. Deltas bind exact
checkpoint bytes to their immediate retained DAG parent and use bounded chains;
full keyframes or an unprofitable/oversized-delta fallback reset depth. PNGs stay
full and lossless. No redundant full checkpoint is published for a delta point;
restore reconstructs transiently, and pin explicitly exports a byte-identical
standalone full state. New delta manifests use a version fence; older full
histories remain readable. Validate chains and images before restore or forward
execution. Status reports encoded payload, canonical metadata, raw reconstructed
bytes, PNGs and input journal separately; live QCOW2 growth remains separate.
Codec work is bounded with deadline checks before/after, rather than interrupted
inside zlib. N21 additionally admits atomic stopped
`frame_inputs` and scheduled edges with token/epoch/generation ownership,
separate from ordinary physical leases. Native capacity is two edges only when
the PS/2 FIFO/controller output is quiescent, zero otherwise. Validate the whole
schedule before dispatch; an incomplete prefix stops scripts without a retry.
Accepted input makes the current timeline point dirty until a new renderer
child is captured or restored; pinning dirty points refuses, and
`timeline_rewind(frames=0)` restores the cached current point.

Instrumentation format 2 preserves held QCodes, PS/2 modifiers/queue, controller
state and the exact throttle deadline. Cold restore validates the loaded device
proof and adopts a fresh token/epoch without injecting makes again. Foreign
input invalidates an active owner. Ordinary leases/pending input/schedules
still require resolution before checkpointing; release all owned keys before
switching back to ordinary physical input. N20 remains released-input only.
Producers advertising `frame_key_repeat` generate eligible held-key repeats on
native PS/2 virtual time. Format 4 restores the guest's rate parameter and next
deadline. The stopped `keyboard_state` reports this phase as
`keyboard.frame_key_repeat`. Other producers retain the earlier held-only
profiles. Guest consumption and partial-memory policies require separate proof.
Hooks and task-private RAM/fetch layers use the existing full checkpoint
contract, including native task/IRQ state. Earlier nonordinary stops do not
create a completed frame or trigger another continue. Limits include the root
and retained branches (default 16 points, maximum 128), cumulative state/PNG
payloads (default 512 MiB, maximum 1 GiB), per-state/per-image bounds and the
earlier-binding 256 MiB project runtime-artifact cap. Live QCOW2 growth remains
separate. Nine direct native witnesses cover renderer history, cold restore,
early stops, controller guards and task-private IRQ/layer/hook preservation.
See `docs/DOS_QEMU_MIGRATION.md` for the API example and exact receipt.

## Check an installation without a game

```sh
fdisbull dos-migration
fdisbull dos-migration --surface debug-save-state
fdisbull doctor --backend qemu-dos --executable /path/to/qemu-system-x86_64 \
  --qemu-firmware /path/to/qemu/share/qemu --qemu-transport pipe \
  --output /private/qemu-core-check
```

The core doctor requires QEMU 9.1+ and runs an authored boot sector.
Its `guest_os_validation` remains `not_run`. A minimal build may lack
stored-display capture.

For a FreeDOS checkpoint check use a QEMU build with the DOS checkpoint
extension. Supply all three additional inputs explicitly. No game or
assembler is needed.

```sh
fdisbull doctor --backend qemu-dos --executable "$FDISBULL_QEMU_DOS" \
  --qemu-firmware "$FDISBULL_QEMU_DOS_FIRMWARE" --qemu-transport pipe \
  --freedos-runtime "$FDISBULL_FREEDOS_RUNTIME" \
  --dos-mcopy "$FDISBULL_QEMU_DOS_MCOPY" --qemu-checkpoint-tool "$FDISBULL_QEMU_IMG"
```

Require `status` and `guest_os_validation` to be `passed`. Verify
`native_state_restored`, four reaped machines with no forced cleanup, and
matching `freedos.original` and `freedos.restored` values. The expected
buffer is `41424344` and the DOS exit code is 37. The original input
directory is unavailable at restore. This checks one file continuation
without qualifying drivers, games or timing parity.

`pipe` uses private POSIX process streams/FIFOs without a network listener.
Explicit `--backend qemu-dos` still defaults to `unix` in `fdisbull debug`.
Dispatched control failures are terminal when their outcome is uncertain.

## Launch a caller-owned DOS disk

Keep source disks, project databases and runtime artifacts outside Git. A
native DOS disk has complete 512-byte sectors, a boot signature and at most
64 MiB. Standard floppy sizes use A:; other sizes use the IDE disk. The basic
profile uses one 486, 32 MiB and no network. Configuration is not boot proof.

```sh
fdisbull dos-profile /private/DOS.img
fdisbull import /private/DOS.img /private/dos-native.fdb \
  --arch x86 --bits 32 --base 0 --entry 0
fdisbull debug /private/dos-native.fdb --backend qemu-dos \
  --executable /path/to/qemu-system-x86_64 --game-dir /private \
  --qemu-firmware /path/to/qemu/share/qemu --qemu-transport pipe
```

The 32-bit raw file-address view allows a whole floppy in the project; actual
instruction width comes from observed CPU state. Raw disk offsets are not a
loaded program's source addresses. The machine starts paused at reset. In the
same retained JSON server, use the returned run ID with `debug-breakpoint` at
`0x7c00`, `debug-run`, `debug-registers`, and explicitly physical/virtual
`debug-memory`. `debug-step` is one instruction boundary, without the DOSBox
count option. A data watch uses `debug-breakpoint` with `access` and `length`.

Prepared `dos-profile --cpu max --memory-mib 64` output can be supplied as the
`guest_profile` object to JSON `debug-launch`. For installed QEMM or DESQview,
select its existing pinned profile with `--guest-profile qemm` or `desqview`;
report ingestion and actual kernel compatibility remain separate evidence.

Project identity, admitted profile and private runtime copy must agree. QEMU
runs with a disposable disk snapshot over that copy, preserving the source
disk. Closing discards runtime disk changes. An explicit firmware directory is
recorded by file hashes at admission; the default firmware path is unpinned.

Use scripts with `backend: "qemu-dos"` for the supported native operations.
Unknown or unsupported operations must refuse before execution. Stored trace
completion and display-surface capture do not acquire DOSBox fetch/frame
semantics just because their method names resemble each other.

## Keep the fallback testable

Launch an original COM/MZ project with
`--backend dosbox --executable /path/to/dosbox-x` when a migration gap
or late regression requires comparison. Retain the old executable,
its preparation recipe and native regression tests. A raw disk project and a
COM/MZ project have different address mappings; never silently convert them or
restore one emulator's checkpoint into the other.

Record the exact application boundary used by a fallback save. For the
Five Dice fixture, stop before the game's blocking DOS read and confirm
the key release before saving. For Snake, the DOSBox-X recipient needs to
enter its paused mode 13h screen before loading. Compare indexed video RAM
and a newly published frame before sending more input. A returned load
receipt alone does not verify the next image or game action. QEMU uses a
separate workspace checkpoint for the directory-backed Snake launch.

Transfer slices in dependency order: core; DOS process/drivers; traces/events;
clock/media/input; checkpoints; layers/hooks/block services; histories;
workflows; compatibility and fallback campaigns. QEMM, DESQview, Windows and
real games each require actual runtime evidence beyond the authored snippets.
An explicitly cooperating COM can advertise `dos_block_services` under
`agent.capabilities.native_capabilities`. Use `debug-block-service` with
`action="status"` to get the current session and epoch. Configure a region
table with a mask and a stored UIL package or an explicit original choice.
At the guest's declared stop, begin one request, notify and join any text
requests, then commit once. Cancel writes the guest cancellation response.
Discard retires a local ticket without writing. The guest must run and
consume the response before any score or display effect is established.
After restore, select again under the new session. Do not reuse tickets.
This profile covers two u16 inputs, one u16 score and up to 80 bytes of
printable CP437. Custom opcode hooks and external providers stay disabled.

## Launch an original DOS process

When an EXE has both a DOS bootstrap and an embedded LE image, choose the
launch view explicitly. Use `fdisbull import TARGET.EXE target.fdb --image mz`
or `Project.create(database, source, image="mz")` to start the DOS stub.
An automatic LE import selects the protected image on builds that
recognize it. That image has no standalone DOS checkpoint. Keep the
original file intact and verify the running LE source separately after
the guest switches modes.

For an original COM/MZ project, select `qemu-dos` with a separate
`dos_boot_image`, `dos_mcopy`, `dos_startup_batch` (default `FDAUTO.BAT`) and
`dos_arguments` (literal CP437 command tail, at most 126 bytes).

```sh
fdisbull import /private/game/TARGET.COM /private/target.fdb --image com
fdisbull debug /private/target.fdb --backend qemu-dos \
  --executable /path/to/qemu-system-x86_64 --game-dir /private/game \
  --dos-boot-image /private/DOS.img --dos-mcopy /path/to/mcopy \
  --dos-startup-batch FDAUTO.BAT --dos-arguments ' ALPHA.TXT /Q' \
  --qemu-firmware /path/to/qemu/share/qemu --qemu-transport pipe
```

The startup batch must already exist and return. Staging preserves its original
bytes and CONFIG files, appends an authored loader invocation, and uses private
disk copies. Required drivers/assets must already be on the FAT12/FAT16 boot
image; no host directory is mounted. COM2 is reserved for the loader protocol.
Conflicting names, changed source/disk, patched project versions, secondary
executable formats and inconsistent observations are refused.

`debug-dos-process` returns the real PSP/parent, MCB allocation, entry registers,
initial source map, environment segment, tail/FCBs, driver-chain observations
and process lifecycle. On a stopped, unlayered real-mode process, pass
`include_children=true` to read `child_allocations` from the DOS allocation
chain. These direct PSP links can include residents. Recheck them after
restore. DS alone can point into firmware during a BIOS call. Machine controls
use runtime addresses by default. Choose `view="static"` explicitly to set a
supported project breakpoint.
The entire file-backed module is verified after ordered MZ relocations and
the exact DOS startup stack writes recorded in `loader_writes`. Initial load
verification is not continuous proof after self-modification or overlay loads.

The internal parent-return breakpoint yields `guest_exit` or `guest_tsr` only
after a matching helper report and DOS return category. Nested child completion
does not complete the selected process. Resident results retain observed
allocations and vector changes, without inferring which TSR instruction ran or
claiming vector-change causation. Exit/residency changes the capture epoch;
machine close invalidates live ranges. A failed observation is not a DOS exit.
The machine remains stopped and owned after a verified return.

Entry accepts observed real mode and selected V86 DOS load-only cases.
For FreeDOS with JemmEx, prepare the private floppy as described in
[DOS drivers and QEMM](dos-drivers-and-qemm.md#freedos-with-jemmex).
Select `--guest-profile jemmex-freedos --dos-startup-batch FDAUTO.BAT`.
For EDR-DOS use `--guest-profile qemm-edr --dos-startup-batch DAUTO.BAT`
with a prepared private DOS boot image. Inspect `v86_context`, the PSP and
the loader hashes. The V86 source mapping is inactive, including after a TSR
return. Use `save_machine_state` and `load_machine_state` for VM continuation.
For stopped inspection use `state.get_registers` and `memory.read`. QEMM can
be in a flat 32-bit protected context while the game waits for a key. Use
an explicit linear or physical address in that mode. Only V86 stops permit
paragraph addresses. Check `page_readback` for virtual reads. Neither write
RPC is offered for a V86 launch. A JemmEx profile has no QEMM observation.
DESQview uses the raw machine profile and the automatic task tracker.
After a window switch verify the running task, process and physical source
ranges again. A task can keep its virtual address and move to another page.
Repeat the observation after loading a checkpoint in a new capture epoch.
The private `desqview-game-native` case checks the saved MS.COM monitor
and a second DOS window. Use DESQview Zoom to uncover the game's text cells.
Read the score after input and the separate output line after DOS `TYPE`.
The game also needs a current source and process observation at its DOS
keyboard return. Check AL and the mutable board separately from the two
verified code ranges. A task handle from an earlier epoch is insufficient.
See the driver guide above. A registered device header or the
authored SYS initialization test does not establish arbitrary device I/O.
Source tests require real QEMU/FreeDOS and independent authored COM/MZ/TSR
witnesses; production uses the packaged helper without requiring NASM.

## Capture register and execution events

### Relate source boundaries to virtual time

The protected LE workflow above also covers event capture and clock joins.
Read its “Capture register and execution events” section for the JSON calls.

## Read stopped DOS diagnostics

On an active local QEMU DOS process, check
`debug.call('agent.capabilities')['diagnostics']`. Only exact `HELP`, `CPU`
and `PIC` requests are available via `debugger.execute_command`. Preserve
`raw_output` and inspect `parse_status`. A successful command may have only
unparsed text. Read the ordered records via `debug.output.read` with the
current `session_id`, a positive `limit` and a null initial `cursor`. Follow
`next_cursor` until null. `CURSOR_EXPIRED` can mean lost history, so record
the gap. The VM retains 1,024 records. Drop cursors on restore. Keep
`debug-diagnostics` byte offsets for the QEMU process log separate.

## Select an ordered source stack

Read `caps = debug.call('agent.capabilities')` on the stopped process.
If `layers.configure` is in `caps['layers']['methods']`, read
`current = debug.layers()`. Supply the ordered project source layer IDs via
`debug.call('layers.configure', dict(session_id=caps['session_id'], expected_generation=current['generation'], active=ids))`.
An empty list clears the source stack. Read the returned generation, and
refresh both guards after restore. Keep raw backing and task-specific stacks
on their separate native routes. Do not retry an uncertain transition.

## Save and restore a stopped DOS process

Check `debug.call('agent.capabilities')['checkpoints']['methods']`.
When available, use
`saved = debug.call('state.save', dict(session_id=debug.session_id))`.
Pass the project artifact to
`debug.call('state.load', dict(session_id=debug.session_id, artifact=saved['artifact'], sha256=saved['sha256']))`.
Use the returned `session_id` and `native_result.controls` after restore.
Discard all old control IDs, operations and cursors. Full workspace saves
include private DOS handles. Host files remain unchanged. A name is a label
without a path. Retain the artifact ID and digest for project reopen.
Keep DOSBox-X saves and owned-machine or LE checkpoints on their own APIs.

## End a local DOS session

For ordinary use let the debugger context close. To request and read back
explicit cleanup, finish pending operations and save needed state first.
`debug.call('session.stop', dict(session_id=debug.session_id, scope='owned-machine'))`
closes the entire stopped QEMU machine. Pass its `operation_id` to
`execution.wait` with `timeout_ms=0` on the same session. A `session_closed`
reason leaves the program's exit code unknown. Only `guest_exit` or
`guest_tsr` records an actual DOS return.

## Queue input and observe clocks/surfaces

For a stopped active virtual-clock process, check
`debug.call('agent.capabilities')['timing']['guest_ticks']`. If available,
`debug.call('execution.timing')` returns whole milliseconds and `virtual_ns`
on `QEMU_CLOCK_VIRTUAL`. Compare only within a matching session and clock
epoch. Omit speed fields. Use the separate native budget for execution.

When `input.keyboard.frame_edges` is listed, inspect `frame_keys` and
`frame_edge_capacity` in the keyboard state. Pass `edges` as a list of
`dict(key='a', pressed=True)` objects with distinct keys. Keep ordinary
leases and schedules clear. Check guest consumption after advancing and
release frame-owned keys with `pressed=False`. A checkpoint can preserve
both holds and queued device bytes, so read the new session before sending
any input.

For a stopped local DOS process, inspect
`debug.call('agent.capabilities')['input']['keyboard_rpc']`. Use only listed
calls. The timed `input.keyboard.press` and `input.keyboard.type` calls need
the corresponding virtual-clock extension. Pass modifiers as comma-separated
names to the RPC. For `input.keyboard.down` supply a key and a new
`uuid.uuid4().hex` lease, then reuse that exact lease for `input.keyboard.up`.
Keep the direct SDK's lease tokens separate. Inspect `input.keyboard.state`
for pending edges and dispatched holds. Advance the guest explicitly and
verify that it consumed the intended key before sending another action.

While stopped, queue `keyboard_key_down(key)` and use its returned `lease` with
`keyboard_key_up(lease)`. The shared `keyboard.key_down/key_up` namespace works
too. `mouse_move_relative(dx,dy)` queues relative controller deltas;
`mouse_button_down(button)` and `mouse_button_up(lease)` own the matching
physical button. These are machine devices, including after a DOS child exits.
Relative motion does not identify pixels or supply a DOS INT33 mouse driver.

For a floppy guest with CuteMouse 2.1b4 in mode 13h, an active retained raster
and virtual/precise timing, check `input.mouse_rpc` in local capabilities.
`debug.call("input.mouse.state")` gives live driver coordinates and
`mouse.source_pixel`. Pass its exact `session_id`, `mode_id` and `frame_id`
to `input.mouse.move` with a small source-pixel target `x,y`. Run and observe
the landing before using `input.mouse.button` with the refreshed selection,
`button` and a boolean `pressed`. Check guest button state after both press
and release. The original QEMU press retains a physical lease if the guest
leaves the supported profile. Queue acceptance does not prove consumption.

For a larger move, check `input.mouse_step_toward`. Set `step_toward`
to true to queue at most four counts per axis. The JSON methods
`debug-mouse-observe-int33` and `debug-mouse-move-int33` use `run` and
the latter takes `x`, `y`, `stream`, `frame_id` and optional `step_toward`.
Obtain the exact selectors from the observation's `raster`. Use
`mouse.observe-int33` and `mouse.move-int33` in a `qemu-dos` script.
Run separately, inspect the stop and re-observe. A predicted coordinate
does not establish delivery.

Snake uses CX directly in its buttons. For the pinned driver and this
program, source pixel (144, 152) corresponds to the step control at
guest (288, 152). A redraw can invalidate the stream after the press.
For a partial `debug-click` with `release_owned_button`, verify the
application effect and the one outstanding `click.lease` with no pending
edges. Queue only `debug-mouse-button-up` for that lease. After bounded
execution verify the release and the application counter, then start a
fresh stream and select a completed frame. Never replay an uncertain
press. Resolve input before saving a checkpoint.

For a pinned scene-1 object, `debug-scene-click` accepts the current
`session_id`, `mode_id`, `frame_id` and `delivery="observed-int33"`. Explicit
`position_cursor=true` allows measured motion. Also set `handle_popups=true`
only for one known click handler with pixel conditions and a point outside
the named object masks. Use full evidence. Both clicks share the object
budget and 32 motion packets. Inspect `popup.observation` for the first
receipt. A stop may precede any target input, including when the popup
press was delivered. Check `next_action` and outstanding leases first.

By default, `run(timeout_ms=...)` sends one GDB continue and at most one QMP input
batch, then reads the same native stop. Inspect `input_delivery.delivery`: either
`qmp_accepted` or `not_dispatched`. An early breakpoint can retain pending
input or follow acceptance before any guest consumption. `guest_consumed`
stays `None`; establish consumption with independent guest RAM/register/driver
evidence. Unknown delivery closes the VM without replay. Pending input blocks
step/trace/unbounded resume before execution.

`input_state()` reports the owned queue and leases. `input_cancel_pending()`
discards only unsent transitions; accepted holds still require explicit
release. Closing invalidates leases without pretending release code ran.
Limits: 256 pending edges, 64 leases and relative deltas -32767..32767.
Pixel clicks and frame-edge timing remain unsupported. The separate
`virtual_keyboard_press`, `virtual_keyboard_type` and `virtual_mouse_click`
capabilities below supply one timed native chord, bounded US-layout text or a
physical mouse-button pair.
Make and break in one batch specify order, not a hold duration.

JSON routes are `debug-keyboard-down/up/state`, `debug-mouse-move-relative`,
`debug-mouse-button-down/up`, `debug-input-state`, `debug-input-cancel-pending`,
`debug-clock-observe` and `debug-capture-surface`. Script operations are
`keyboard.key-down/up/state`, `mouse.move-relative`, `mouse.button-down/up`,
`input-state`, `input-cancel-pending`, `clock-observe` and `capture-surface`.
Alias a down result and use `$alias.lease` for its release. Failed scripts
that touched physical input close the owned VM. Native input/capture/clock
operations refuse caller-owned database transactions during full preflight.
Their native I/O inherits the saved script's one host-time deadline; prior
channel bounds are restored afterward. Windows whole-machine snapshots refuse
pending or held machine input because their current sidecar cannot restore
these physical leases. Release/cancel explicitly before requesting a snapshot.

Select `qemu_clock='instruction'` in Python/JSON launch or
`--qemu-clock instruction` on the CLI for one TCG CPU with
`-icount shift=7,align=off,sleep=off`. `Project.machine` uses
`clock_profile='instruction'`. Default `standard` leaves the launch unchanged.
`clock_observe()` records `query-replay.icount` only for the explicit profile,
with a machine epoch, sequence and a separately labelled host timestamp.
Without that profile the counter is explicitly unsupported. `guest_ms` and
`virtual_ns` are `None` in the stock profiles: idle timer warps mean `count * 128` is not all
elapsed guest time. This is neither cycle accuracy nor exact live count/time
stopping. The instruction profile changes timing and must be chosen explicitly.

The optional `qemu_clock='virtual'` profile requires the fDisBull API1 clock
extension on QEMU10.0.13; stock QEMU is rejected before guest execution. It
uses the same single-CPU fixed-icount settings, observes
`QEMU_CLOCK_VIRTUAL` directly as `virtual_ns`, and keeps `guest_ms=None`.
The virtual profile also selects `-rtc base=utc,clock=vm,driftfix=none` and pins
that RTC policy in its machine identity. UTC seeds the calendar at fresh launch;
subsequent RTC progress follows virtual time, including paused checkpoints.
This does not fix a universal calendar epoch. States with the earlier implicit
host RTC require their original tool/launch policy; they cannot be loaded as
VM-RTC states. Standard and instruction-only profiles keep their prior settings.

Use `clock_advance(delta_ns, timeout_ms=1000)`, JSON `debug-clock-advance`,
or script `clock-advance`. Integer durations are 1..60,000,000,000 ns.

Each budget arms one virtual timer and issues one GDB continue, retaining
earlier break/watchpoints, DOS exit/TSR and physical-input delivery evidence.
Inspect the original `outcome` and `clock_budget` together. The latter records
the token, requested duration, start/deadline/fired/stopped times, elapsed time
and overshoot. `deadline_reached` says the timer fired; an early stop has no
firing time. Do not infer consumption, a completed frame, cycle accuracy or
an exact arbitrary-nanosecond cutoff. The extension's own pause is SIGINT;
real debugger traps stay SIGTRAP. A timer at a matching PC cannot fabricate
an execution breakpoint or a DOS parent-return event.

The host budget covers lock admission through final readback, cleanup and
persistence, intersecting existing script/channel limits. Unknown arm/cleanup
or expired post-execution observation closes the VM without replay. Cleanup
must prove both the timer and deferred stop request are gone. Reset/restore
invalidate the native epoch; migration after budget use is blocked. The
source repository's `native/qemu-clock/` contains the pinned patch and build
contract; the Python wheel alone does not provide a patched emulator.

Host startup budgets also differ from guest boot delays. The I/O witnesses
explicitly use FreeDOS `SWITCHES=/F` to omit its F5/F8 delay for both profiles;
the ordinary baseline exceeded 15 host seconds while still inside that guest
wait. Production preserves caller CONFIG files and never skips prompts or
extends a deadline automatically. This is post-boot I/O evidence on a declared
test configuration, not arbitrary boot-time qualification.

For a retained source raster, inspect
`debug.call('agent.capabilities')['video']`. Check `methods` and
`screenshot_encodings` before starting a stream with `debug.video_frame_start()`.
Use `frame.step` to advance it and check `completed` before reading
`video.screenshot` or `video.probe`. Compare `frame_identity` and
`state_revision` on all three replies. Read the retained image with the
new session ID after a full restore and before stepping again. Application
readiness and frame/CPU atomicity remain unknown.

`capture_surface(name)` stores PNG bytes, unique capture ID, run/dimensions/hash,
selected CPU state and a stopped before/after clock bracket. By default
`screenshot()` uses the same path. Metadata is `source='qemu_display_surface'` with
`completed_guest_frame=None` and `guest_frame_id=None`. It can contain a
half-drawn screen; a capture ID proves no new frame or UI readiness. Standard
clock stability remains `not_observable`; instruction-profile stability is only
the observed counter. The virtual profile checks its direct clock as well.
A changed stopped bracket closes the VM and refuses it.

If `agent.capabilities.native_capabilities.screenshot_source_advance` is
present and enabled, `debug.screenshot(advance_source_frames=3)` explicitly
runs a started source stream after passive screenshot hooks. The literal
count must be 2..128. Use the same parameter with `debug-screenshot` or a
saved QEMU DOS `screenshot` step. Keep hooks enabled, `require_fresh_frame`
false in any stored policy, and physical queues and leases clear. The first
scanout may contain earlier rows. Check `screenshot_hooks.source_preparation`,
the final frame identity and layer restoration. An earlier stop interrupts
the request. Inspect retained evidence without repeating execution. The
guest is advanced even if a subsequent capture or post-hook fails.

The independent native witness checks BIOS AX, IRQ1 make/break bytes, IRQ12
mouse packets, separate consumption/draw points and PNG pixels under QEMU
10.0.13/FreeDOS1.4. This does not qualify real games, QEMM/DESQview, Windows,
broader sound devices, a completed guest-frame fence or legacy guest-time
scheduling parity. Keep those gates distinct from the native observations below.

## Advanced input and display contracts

Continue with [scheduled input and display observations](dos-qemu-input-display.md)
for physical-input batches, retrace scheduling, keyboard/mouse helpers, VGA
configuration and declared pixel displacement, SB16/OPL2 audio and passive mixer gains.
