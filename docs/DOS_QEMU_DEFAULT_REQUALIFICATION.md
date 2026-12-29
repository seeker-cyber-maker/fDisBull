# QEMU default candidate, local qualification

This assessment covers new DOS launches on
`25fd781157abf9141a66b1d94981dd20b99c6d37`.
The [default candidate](DOS_QEMU_DEFAULT_CANDIDATE.md) selects `qemu-dos` for
a new original COM or MZ program when the caller omits the selector. It
keeps explicit `dosbox` and `dosbox-qemu` recovery. A missing native input
stops startup. Neither an input error nor uncertain execution authorizes
an automatic retry with another engine.

**All 145 operations in 18 groups and all seven campaigns passed their
scoped local reviews.** The integrated `dos-migration` command verifies
those decisions in the candidate. Eligibility covers review of this local
default. Existing installations and DOSBox-X recovery remain unchanged.

## 0.35.0 integration disposition

The 29 December reconciliation joins the QEMU default at `83b84030`
with the historical 0.35.0 integration head `9853c999`. This supplements
the [November disposition](CONTRIBUTION_DISPOSITION_0.35.md). Relative
to `829453ec`, all 1,436 changed historical paths are accounted for.

| Disposition | Paths | Reason |
| --- | ---: | --- |
| Identical | 1,161 | Same Git object and mode on both lines |
| Previously reconciled | 84 | The `b6e86459` snapshot already carried the combined implementation, including the shared library, five-artifact package contract, backend dispatch and archive-only GitLab policy |
| Subsequently updated | 191 | The snapshot had the exact historical versions. Later changes include the `7d20c574` parity integration, both DOSBox-X patch sets and newer checks for stopped state and restore |

Among those paths, 180 were added on both lines and 66 had conflicting
edits. The 246 conflict resolutions retain the newer implementation.
The resolved index matched the entire `83b84030` tree before this note.
The merge preserves both histories. The qualification policy, production
control and health checks from `9853c999` are unchanged. The shared
CPU and differential work at `1c024da9` stays separate. Both explicit
recovery routes remain available.

A source freeze still requires [exact-source qualification](RELEASE_PROCESS.md)
by n8n before release. Historical results remain scoped to their recorded
sources and machines. The Linux x86-64 workers' explicit DOSBox-X checks
do not establish implicit QEMU DOS operation with a Linux x86-64 producer.

### PE64 follow-up

The freeze includes the exact `tests/test_wine_deltas_native.py` change
from `caca610319fe333a288c46540498737656508db6`. Its preimage is identical
on the historical release, the QEMU candidate and the patch's parent.
The authored checkpoint test steps one decoded NOP before measuring
deltas. It checks the thread, registers, instruction bytes, counter and
resume flag. It never writes the flags directly. The original PE64
runtime, Windows selection and mandatory native test remain in place.
The other Win16 and Wine changes from that development line stay on
their own branch.

The source index retains its 1,135 earlier entries and adds the old
and new test identities under `windows-shared-core-regression`.
Only the index digest literal changes in the reader. This is a source
integrity check. The test supplies no new guest results to the DOS
review. n8n must execute the native PE64 case on the frozen SHA.

## Live migration gate

The original assessment commit is `772d18d0`. The gate uses its
[unchanged decision record](../src/fdisbull/data/dos-default-review.json)
and a [source index](../src/fdisbull/data/dos-default-sources.json).
The original ledger, legacy decision pins and work plan still identify
the earlier DOSBox-X review. Their hashes must match before candidate
decisions can be linked to them. Each candidate operation identifies its
own group's evidence in `review_sha256`.

The source index associates each file's original SHA-256 with an index
into `scopes`. These sets cover the modules observed in the selected
runs and their instrumented children, the prior module lists, declared
sources, tests, native inputs and packaged resources. The separate
`integration` map identifies the changes to implement and test the gate,
correct default descriptions and bind the isolated PE64 test. A null original pin denotes a new
integration file. The reader also checks its own source against
`reader_sha256`, excluding only the assignment that pins the index.
The original guest comparisons belong to `25fd7811`.
No fresh guest result is inferred solely from checking the installation.

The verifier checks installed module origins and file contents on every
request, including the shared core and Player. Source audits additionally
check the selection plan, tests and native patches. A changed input reopens
its consuming decisions and their dependents. Missing or inconsistent
review records prevent qualification. To inspect the active installation
and, separately, the full source checkout, run

```sh
fdisbull dos-migration
fdisbull dos-migration --surface execution.step --details
python3 -IB scripts/audit_dos_qemu_coverage.py --require-current-reviews --require-history
```

A matching result reports `status=qualified`, `default_switch_gate.eligible=true`,
zero unqualified surfaces and an empty list of unqualified campaigns.
The candidate remains local. A stale installation reports `in_progress`.
The gate never chooses a replacement backend for a failed operation.

## Read a decision

The assessment contains named case bindings, producer and input hashes,
current measurements and review for each group. The [verifier](../scripts/verify_qemu_default_requalification.py)
uses the Python standard library and Git. Run these commands from the integrated
candidate checkout with `25fd7811` and `772d18d0` in the local Git history.
The verifier checks the original Git objects and the specific changes
that connect the decision record to the live gate.

```sh
python3 -B scripts/verify_qemu_default_requalification.py
python3 -B scripts/verify_qemu_default_requalification.py --explain execution.step
python3 -B scripts/verify_qemu_default_requalification.py --explain checkpoint-contract
python3 -B scripts/verify_qemu_default_requalification.py --explain qemm-and-protected-v86
```

The first form verifies the public record and its relationship to the candidate
tree. The lookup accepts any of the 145 operation, 18 group or seven campaign
identifiers. An operation inherits its group's verdict. The named functions and
`asserted_cases` identify its direct coverage. A run's `suite_cases` counts the
entire selection, which may also supply other operations.

Qualification applies to the stated contract. The inventory still describes
144 routes or surfaces as partial, and static analysis and artifacts as
retained host code. A local pass does not broaden those contracts. For an
operation, `inventory_contract` shows the original native route and limits.

To check the private evidence, set `CURRENT_LOGS` and `PREVIOUS_LOGS` to the
two local run directories. Pass `--logs` alone for the current evidence.
Adding `--previous-logs` checks the 229 earlier JUnit reports against the ledger,
reconstructs their selected cases and compares the order of the shared cases.

```sh
python3 -B scripts/verify_qemu_default_requalification.py \
  --logs "$CURRENT_LOGS" --previous-logs "$PREVIOUS_LOGS"
```

The [regression controls](evidence/qemu-default-25fd7811/check_controls.py)
exercise the 170 lookups and reject 43 altered inputs. The checks run
without either private log directory.

```sh
python3 -IB docs/evidence/qemu-default-25fd7811/check_controls.py
```

The verifier reads files only. It does not run an emulator, import the
application, restore a save or change policy. With current logs it verifies
the run manifests, emitted cases, file hashes, process evidence, runtime
identities and operation-to-test bindings. It checks retained observations
and the reviewed evidence digests. It cannot regenerate measurements from
guests or independently recreate an earlier reviewer's judgment.

## What was measured

The [plan](DOS_QEMU_PARITY_WORK.json) assigns each public method, RPC
and extra surface to one group. The review checks each operation against
its original contract hash and a named test within that group's selection.
A group also needs its own outcome checks and independent review. The
plan orders the work. Earlier reviews also name groups that supplied
observations. All of those dependencies must close together. A failure
holds every dependent decision open.

The 85 Python methods, 37 backend calls and 23 additional surfaces use
192 named selections. Their 233 required roles were supplied by
232 distinct runs, with 13,980 passing top-level cases and 44 recorded
subtests. Different roles can exercise the same case. Multiple groups
can use the same run. The Linux display refusal and the separate
installation checks are additional controls.

| Group ID | Operations | Required roles |
| --- | ---: | ---: |
| `core-control` | 29 | 42 |
| `source-and-protected-dos` | 8 | 28 |
| `runtime-memory-adapter` | 3 | 8 |
| `trace-events` | 5 | 7 |
| `clock-and-physical-input` | 16 | 24 |
| `coherent-frames` | 9 | 20 |
| `coordinate-mouse` | 3 | 13 |
| `checkpoint-contract` | 6 | 26 |
| `layers-and-controls` | 12 | 14 |
| `screenshot-hooks` | 1 | 12 |
| `histories-and-trials` | 19 | 8 |
| `workspace-files` | 14 | 9 |
| `macro-movement-proof` | 3 | 13 |
| `scene-workflows` | 13 | 18 |
| `remote-consumers` | 1 | 22 |
| `native-display-window` | 1 | 4 |
| `planned-block-services` | 1 | 3 |
| `hardware-driver-campaigns` | 1 | 45 |

| Campaign ID | Selections | Required roles |
| --- | ---: | ---: |
| `native-dos-program-and-tsr` | 18 | 26 |
| `qemm-and-protected-v86` | 11 | 19 |
| `desqview-task-switching` | 7 | 10 |
| `real-game-comparison` | 23 | 28 |
| `windows-shared-core-regression` | 2 | 2 |
| `cold-restore-and-epoch` | 41 | 60 |
| `dosbox-fallback-rehearsal` | 11 | 11 |

A selected role distinguishes the program, runtime and origin being
verified. For example, QEMM and DESQview have source and installation
checks. Several functions compare one QEMU build with two DOSBox-X
builds. The two producer-substitution directions use the opposite image
order. One protected-code case is already selected by the full native
Doom run. The verifier requires exactly that case in its supplying
suite and counts the containing run once.

### Producer and origin checks

| Runtime | SHA-256 |
| --- | --- |
| macOS ARM64 QEMU DOS | `77f3e5f43e48209c37d16ca7662aac93b44f942196b0e7c106fef4d13ec38aee` |
| Linux ARM64 counted-step QEMU | `5e1b501e61c1110d63713deffabad38db6d6f4857a7f9d29e9f9d0e9eeccecdc` |
| Rebuilt stable DOSBox-X | `55b6cd56f8a1eabf97a2deea45f4407693adcc74c14d3e9be820829d16a62952` |
| Rebuilt layers DOSBox-X | `768d16b060150dac3145448c65070f644134e80022ff5fca83ea8fd24145006b` |

Some tests use other explicitly pinned producers, including the raw machine,
page remapping, retrace and synchronous disk profiles. Each record has its
own input hashes. The rebuilt references differ from the historical binaries.

The installed packages and their sources agreed on the 11 repeated
vendor profiles. Some earlier staged cases recorded the files actually
loaded but lacked the separate three-package startup probe. A later cold
lookup used their recorded interpreter and import path. The assessment
distinguishes those lookups from checks made at launch.

The current consumer selection retains all 1,065 earlier cases and adds
four v1 text-host checks. The first run loaded Player from the checkout
and failed the installation audit. The corrected run bound the five Player
modules to the wheel. Two probe commands disable Python site startup.
Thirteen scene CLI commands explicitly select checkout code. Those
subprocesses do not establish separate installed-package import coverage.
The native macro tests configure a stable reference but exercise QEMU
alone. The machine identity tests use short authored stand-ins.

| Selection | Earlier | Current | Reason for changed cases |
| --- | ---: | ---: | --- |
| Clock and input host | 839 | 839 | The omitted backend selects QEMU. The retrace refusal now names Rust-DOS. |
| Consumer delivery host | 83 | 90 | The token-list case selects DOSBox-X explicitly. Added direct-session routing and mixed-profile checks. |
| Consumer host | 1,065 | 1,069 | Four cases cover v1 text-host routing and existing saves. |
| Inventory and public host | 853 | 859 | The candidate reopens the historical reviews. Tests distinguish baseline decisions, candidate status and explicit non-QEMU clock refusal. |
| Z controller host | 242 | 251 | The default depends on project format. Added explicit options and missing-input checks. |
| Movement, layers reference | 2 | 6 | Both original DOSBox-X cases remain. Four additional QEMU cases cover settling, obstacles, caller-held input and the first IRQ stop. |

The record lists every added and removed case under the affected profile's
`prior` entry. The verifier requires the reviewed changes for the named
role. A stable/layers swap fails even when both suites contain the same
ordered case names.

## Observations that affect use

- **Stopping and stepping.** The separately approved Linux ARM64 run used
  one 486 CPU and five supervised owners. Python, JSON and the persisted
  script report recorded the same stops at `7c32`, `7c33` and `7c2e`.
  A breakpoint after one completed step ended the second attempt.
  A write watchpoint ended the first attempt with zero ordinary steps.
  The evidence establishes the stops. Instruction retirement remains
  unknown. Pair a diagnostic cursor with its session ID after a restore.
- **Programs and RAM.** In the high-load MZ sample the initial stack word was
  `0000` on QEMU and `a69f` on DOSBox-X. All 24 fresh resident-process
  continuations agreed with their originals on the selected results. They
  retained the marker and the parent exited 17. Each engine rejected six
  stale writes per reference. Paged and explicit physical memory still
  require their own translation or address evidence.
- **Saved state.** The first saved-script controller stopped before running
  any case or starting any guest. The approved replacement ran two
  19-step scripts in opposite alias orders and closed all four owners.
  In the ordinary client tests the checkpoint format stays specific to
  the producer. The restored file cursor was 2 and the next bytes were
  `43 44`. Both orders rejected a foreign producer. The Snake RPC
  comparison used separately supervised receivers for each engine.
- **Memory managers and tasks.** The selected EDR-DOS/QEMM 9.00 and
  FreeDOS/JemmEx NORAM observations cover eight EMS cuts and 24 ledger
  checks. Both manager directions rejected the other profile before
  changing the epoch. The first capture lacked individual diagnostic
  hashes. A separate run of the two directions from each origin recorded
  eight empty writer and reader error streams. The 32 MiB DESQview 2.8
  case recorded 68 menu taps with 18 tracking interruptions and eight
  tracked releases. A stopped window observation says nothing about
  uninterrupted residency between stops.
- **Windows regression.** PE32 passed 18 application checks. The Win16
  profile passed 23 tests, including a transition from seven deliveries
  to nine and a restored jump to `ne:2:0xa5bd`. Both Windows profiles
  use the selected shared core. They do not change the Windows backend.
- **Drivers and file writes.** The selected MS-DOS 6.22 guest reported XMS
  3.00 under HIMEM. Both locked-block continuations exited 42. The two
  EMM386 RAM cases returned four pages. They establish observations in V86
  mode. In two separate DOS workspace tests the guest requested 1,024
  bytes. The carry flag was clear for both the 512-byte write and the
  zero-byte write. Provenance stayed invalid after restore and neither
  result was kept automatically.
- **Time and input.** Two BIOS ticks took 110 ms in both reference
  comparisons. After cancellation, QEMU needed two explicit releases
  while DOSBox-X completed its scheduled releases. Both ended with four
  resolved edges and the same 12 events. The mouse tests use the pinned
  CuteMouse driver. A completed key or button dispatch is distinct from
  observed guest consumption.
- **Display.** An interrupted capture preserved a breakpoint at IP 284
  on each engine. Following frames had different local IDs. In the game
  comparison the observed key count stayed at one during a redraw.
  DOSBox-X exposed a pointer at `(159, 100)`. QEMU reported no pointer.
  The selected raster and screenshot checks do not establish an atomic
  CPU and image snapshot, a fixed frame rate or application readiness.
- **History and trials.** Undo restored the guest word from 4,661 to
  4,660 and froze execution. Recovery allowed replay to 4,661. The
  interrupted script kept two history nodes and ran no suffix.
  DOSBox-X counts recorded intervals. QEMU also counts an initial full
  checkpoint. Use the recorded guest landmarks when comparing the two.
- **Movement.** A rejected move left the caller's hold intact. The
  first interrupt breakpoint stopped without an extra cleanup interval.
  In the interrupted macro QEMU cancelled outstanding input while
  DOSBox-X retained the release until shutdown. The macro's remaining
  steps ran on neither engine.
- **Independent games.** The native-only selection recorded 39 machines
  under the main test process. The paired application results include
  50 screen observations and a final Five Dice score of 37. The
  separate DOSBox-X and QEMU runs can disagree on rendered pixels
  while matching selected guest-state facts.
- **Native Doom.** The PS/2 control read ammo 50 twice, 49 after the shot
  and 49 after release. The keyboard case changed zero ammo pixels
  before input and 300 after the shot. The two 1.8-second observations
  began at ticks 70 and 65 and ended at ticks 133 and 129. These runs
  illustrate why the guest counter, clock and rendered frame each need
  their own evidence. A new 24,702-byte game save loaded in a fresh
  machine with 50 rounds. This is a game save, distinct from a complete
  emulator checkpoint.
- **Stopped preview.** Both idle and active restores revoked the old
  preview. The tests then opened a fresh public stream and preview. The
  non-activating AppKit panel completed three show/hide cycles and
  24 explicit updates. The desktop window number, owner and backing
  RGB observation were checked together. Host input forwarding stayed
  off. Three Python pipe probes deliberately ran in isolated mode for
  end-of-file, timeout and cancellation. They carry no independent
  module trace. The fallback used 51 macOS cases and a separate Linux
  ARM64 case for the missing display. Both SDL readiness checks use
  stubs. The actual reference launch verified a headless, stopped guest.
- **Saves and sound.** Both original 24,702-byte saves loaded in QEMU
  with 50 rounds. For the reference-origin file the quiet interval scored
  0.157 and the shot 0.956 against the sample, with a threshold of 0.55.
  A separate guest returned normally after the shot and quit sequence.
  The paired audio probes distinguish the default mono mix from the
  explicit 16-bit stereo capture. They do not establish sample equality.

### What changed after a fresh-process restore

Each of the four comparisons used a new controller and run. At the
checkpoint the visible CPU, a 64-byte stack sample, the frame, the
native clock and the instruction counter matched. After 700 ms, both
paths had the same input callback times, ammunition of 49 and zero
changed screen pixels. Only the ordinary clock-selected case differed
in exposed CPU fields at that time.

The final column gives the restored arrival minus the original arrival
at the target game tick. Instruction counts are machine counts.

| Producer and checkpoint | Saved tick | Tick at 700 ms | Target tick | Shared ticks | Final difference |
| --- | ---: | ---: | ---: | ---: | --- |
| Ordinary, clock | 502 | 520 | 542 | 23 | −944,512 ns and −7,379 instructions |
| Ordinary, before tick increment | 284 | 308 | 324 | 17 | Zero |
| Synchronous PIO, clock | 414 | 432 | 454 | 23 | Zero |
| Synchronous PIO, before tick increment | 414 | 437 | 454 | 18 | Zero |

CPU and BIOS observations matched at every shared tick. The final
stack, frame and ammunition also matched. In the first row the
registers, instruction pointer, linear PC and address state differed
at 700 ms. Matching a later game instruction does not resolve that
earlier difference.

The [historical receipt](../src/fdisbull/data/dos-migration.json) records
a positive offset and one different BIOS observation in the ordinary
clock case. The older measurement was +464,640 ns and +3,630 instructions
over 22 shared ticks. **The candidate does not reproduce that historical
observation.** The [native game gate](DOS_QEMU_NATIVE_GAME_GATES.md)
requires comparison by actual game tick. The [campaign validator](../src/fdisbull/dos_campaign_reviews.py)
keeps each receipt's signed offset and BIOS count. It checks the magnitude
against the recorded peak and requires complete shared coverage. A fixed
700 ms CPU difference remains visible even if the final arrival coincides.
The other three cases require exact timing at every shared tick.
Only the two synchronous cases use
the separate QEMU executable with SHA-256
`a0f714f5492c6d7ad8fd0cf81a98014528363b5f29ae2b0e550c99c2d3784514`.
They give no deterministic timing guarantee for the ordinary engine.

### Independence from DOSBox-X

Eight native selections ran with no DOSBox selector and a system-only
search path checked for both DOSBox executables. They covered 33 cases.
Five selections used that environment in the main review. The other
three were additional checks of the 17-case application workflow,
one physical mouse case and eight original Doom tests. The 26 additional
cases are excluded from the primary counts. Their node lists, input
identities, installed packages and selected checks match the primary
runs. Their launch and process records are separate.

In the primary three runs no reference launch was observed, but the
search path could locate a DOSBox-X installation. Those runs alone
cannot demonstrate independence. No reference launch was recorded in
the isolated controls either. The Five Dice producer and receiver ran
with a minimal environment. The separate native transfer recovered the
score of 37. Each worker had a distinct process group, verified identity,
recorded exit 0 and confirmed cleanup. The final group
checks found only the already exited leaders. The worker groups do not
contribute separate product import or descendant launch logs.

### Recovery after ambiguous input

One command was dispatched once and its acknowledgement was lost.
Consumption remained unknown. The QEMU owner closed without an automatic
replacement. A separate pending edge was cancelled before dispatch.
Explicit DOSBox-X recovery refused the QEMU state and completed an
authored COM run with exit 37. The DOSBox-in-QEMU bridge recorded
exit 42 on the original path. The fork showed an exit operand of 37.
Its cold-process identity and actual fork exit remain unconfirmed.

## Earlier failures matter

Two DOSBox-X layers launches aborted in the same startup logging routine.
The full core and public-call comparisons later passed in fresh directories.
Two other layers runs reported a corrupt DOS memory-block chain during
cleanup after restoring a checkpoint. In those cases the guests had
already requested normal exits 17 and 37. Each host process returned zero
and was reaped. Both initial tests correctly failed because the debugger
reported interrupted cleanup. Neither failed session was resumed.

Newly created saves in independent profiles passed all four resident
cases and the client alias case. Ten separate DOSBox-X shutdown records
reported clean closure. This does not explain the earlier faults. The first
Win16 exception also remains unexplained. Preserve those distinctions
when assessing startup and shutdown reliability.

Some earlier captures also lacked complete process, import or generated
report records. The assessment uses the superseding evidence and retains
the earlier records. Two standalone device/source checks ran without
Python product imports. Their test selections and observed producers
are checked separately. An earlier protected runtime control retained the
case result but lacked its detailed report. The matching follow-up
verified the five stages, including the CPU and context restore, resumed
paged execution and return to real mode.

The first Doom mouse selection found no pre-created private object
directory and stopped before launching QEMU. A fresh directory was
created for each subsequent native game run. The first keyboard HUD
case captured a 720 by 400 text screen during renderer initialization
at exactly 40 virtual seconds, before any keyboard input. The closed
run remains failed. A separate run with the same timing and assertions
reached the HUD. This does not establish repeatable startup by that
deadline or explain the first delay.

The first historical load used the original 24,702-byte reference save.
The control shot changed ammunition from 50 to 49. QEMU dispatched
F3 make and break on schedule, 80 ms apart. The image after 700 ms
was identical to the pre-menu frame. This observation does not show
that the game consumed F3. A separate run with the same assertions
loaded both game files and measured a quiet interval and a single
shot for the reference-origin file.

The first fresh-process test also stopped before creating a checkpoint.
It captured the same renderer-initialization image as the early HUD
failure. Each of those 40-second virtual intervals counted 312,500,000
machine instructions and ended without overshoot. The two intervals
began at different clock and instruction positions. A fresh run with
the original budget reached the checkpoint and exercised the new
controller. The two startup failures remain unexplained.

The first fallback suite passed its 51 test assertions, but its installation
check failed. The cycle-cleanup test had explicitly put the checkout on
a child interpreter's search path. Its six modules came from source.
The second run used the same tests, loader fixture and two SDL patches
in a separate folder without application sources. The parent and child
loaded the staged distribution. The controller also identified all 17
generated test helpers, including the ones deliberately interrupted by
the tests.

## Promotion and retirement

The [packaged inventory](../src/fdisbull/data/dos-migration.json) and
[decision registry](../src/fdisbull/data/dos-review-decisions.json) are
the immutable predecessor evidence. The installed and source checks
use the separate candidate record to establish current eligibility.
The regular release gate remains unchanged. Neither a live qualification
nor a successful offline replay authorizes activation or removal.

Existing DOSBox-X state files and explicit recovery routes are still
needed. The separate AGI, SCUMM, QP2A and Rust-DOS comparison branch
does not supply evidence for this candidate. Its 85-method comparison
concerns the Python adapters. Rust-DOS uses its own probe and does not
implement the same 37-method dispatcher. Recheck any changed code and
its dependent observations before applying these conclusions elsewhere.
