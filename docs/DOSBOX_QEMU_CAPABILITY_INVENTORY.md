# DOSBox-X to native QEMU: capability inventory

This inventory preserves the migration boundary at
`089c1841c415eb2b5cdfa90d03b6291a07f73919` and reconciles source availability
against `1b3c11736fff947b5b34b6d7014cfe425bd6d074`, with the stereo and bounded
macro, runtime-memory, bounded host-proof, spatial-policy and movement integrations through
`ec3a6ec548a46b3dd2c4f5149446b823c6005891`.
It is a coverage ledger, not a runtime parity claim. Each surface
needs native acceptance, affected DOSBox regressions and a reviewed observable
comparison before its qualification advances.

The [private vendor guest tests](DOS_QEMU_VENDOR_GUESTS.md) add explicit
QEMM 9.00 DOS EXEC and service observations plus DESQview 2.8 task switching,
handle reuse and recovery. Each input has its own test set. A stopped task
observation grants no authority over intervals between stops.

**Keep `dosbox` and `dosbox-qemu` selectable while proving parity.** Unsupported
operations must fail before mutation. An uncertain native result must not trigger
an automatic retry on another backend. Changing the default and removing the
retained runtime are separate gates. The removal gate stays closed while any
required behavior is missing, unqualified, or has no recovery path.

## Current remaining work

The [local default candidate](DOS_QEMU_DEFAULT_CANDIDATE.md) selects
QEMU for new COM and MZ launches. Its [independent requalification](DOS_QEMU_DEFAULT_REQUALIFICATION.md)
covers the same 145 operations and seven campaigns in a separate record.
The earlier observations in this inventory refer to the reviewed parent
unless a candidate result is identified. In particular the ordinary
checkpoint arrival offset changed sign. Both measurements are retained.

The packaged [source inventory](../src/fdisbull/data/dos-migration.json) contains
**145 required surfaces** across 37 backend RPCs, 85 public routes and 23 extra
surfaces, plus **seven required compatibility campaigns**. On the reviewed implementation,
**all 145 operations and seven campaigns have scoped local decisions**.
Run `fdisbull dos-migration` on the intended installation. A current
`default_switch_gate.eligible` permits review of the default only.
It retains both legacy routes and gives no removal approval. Changes to
the implementation or a supplier can reopen the affected decisions.
The Windows review covers the pinned applications and retains the earlier Win16 stops.
The original nine extra surfaces have been joined by fourteen explicit
workspace/file-service surfaces. The combined 0.35 integration includes both
`debug-tracking` and `debug-step`.

The machine-readable [remaining work plan](DOS_QEMU_PARITY_WORK.json) assigns
every identifier to exactly one of eighteen contract groups. It supplies
existing pytest argument lists, explicit runtime inputs, missing adapters and
primitives, and the minimum independent observations for each campaign. The
listed test sets are reusable selections; only separately linked execution
receipts establish results. A missing runtime, skipped native case or absent
primitive remains an open gate.

### Selected hardware and DOS drivers on December 28, 2026

The review covers 32 selections. It links the vendor, workload and device
comparisons to two distinct [Microsoft DOS 6.22 boots](DOS_QEMU_MEMORY_SERVICES.md#microsoft-dos-622-on-the-original-144-mb-installation-floppy)
on private media. With HIMEM.SYS, a 1,024-byte XMS transfer survived a
cold restore. Both paths released the block and exited 42. With EMM386 RAM,
the raw V86 guest reported frame D800h. Both checkpoint positions preserved
the four 4 KiB mappings of each selected 16 KiB page through the next
observed remap and release. No DOS process or exit inference follows
from those machine stops.

Keep the ordinary and synchronous PIO clocks distinct. The QEMU-only
Doom cases, default mono capture and explicit stereo case retain their
own acceptance rules. The review does not establish general device,
sample, timing or application-frame equivalence.

### DOS programs and resident returns on December 28, 2026

The program review links 26 supplying reports across six reviewed groups.
Its 18 selections include COM, three MZ layouts, selected-process stops, both
driver configurations, JSON and saved scripts. The ordinary child consumed
key 107 and exited 37. The parent wrote 0xBEEF and exited 17.

For both AH=31h and INT 27h, the vector, allocation and observed status
survived cold recovery before dispatch and before IRET. The resumed parent
at IP 0x014D, SP 0x0800 and AX 0x6A5B still had a zero marker, then wrote
0xBEEF and exited 17. Each engine restored its own flags (DOSBox-X 0x7202
and QEMU 0x0202). The observed status bytes 2503 and 0003 do not impose
a general AL contract on INT 27h. This covers the selected programs and
stopped boundaries. Checkpoint formats remain specific to their producers.

### Stopped controls on December 28, 2026

The 29 control dispositions cover 35 host, machine, DOS and paired
selections. The [finite Linux check](QEMU_STEP_COUNT_GATE.md) retains the
reviewed d789393a source, its raw floppy and the first terminal stop.
The separately staged Mac checks use the [local DOS client](DOS_QEMU_CONTROL_CLIENT.md).
A breakpoint, pause and DOS exit can race. Their receipts must identify
the first observed event and the correct owner.

Both reference builds supplied the local control, call, diagnostic and
shutdown comparisons. Stopped HELP, CPU and PIC return engine-specific
unparsed text. The CPU table and source matcher agreed at offset 360.
Keep the session ID with the cursor. Restore restarts numbering, so the
same number can later appear in the new stream.
The legacy DOS write routes still refuse. Explicit machine writes require
matching values. The stored-script cases verified successful restoration
and stopped before a later edit on each stale guard.

The current case inventory includes a separate [decision registry](../src/fdisbull/data/dos-review-decisions.json).
This keeps the reviewed Python implementation fixed when the decision
is recorded. A different registry in an audited export reopens the
affected decisions. The two submitted Linux and Mac builds retain their
individual identities. Counts do not imply instruction retirement or
unrestricted control of arbitrary DOS programs.

### Guarded DOS layers and controls on December 28, 2026

The eleven public methods and the local `layers.configure` operation
cover stopped sessions with verified source or explicit live backing.
On the same authored input, QEMU and DOSBox-X both produced these
instruction-fetch and ordinary data pairs as the stack changed.

| Stage | Fetch | Data |
| --- | --- | --- |
| Original | 1111 | 1111 |
| RAM overlay | 3333 | 3333 |
| First execution view | 2222 | 3333 |
| Second execution view on top | 4444 | 3333 |
| RAM removed, first view on top | 2222 | 1111 |
| Original restored | 1111 | 1111 |

Short and near branches used three guarded choices each. The second
iteration always used the original instructions. A counter in a specified
cave advanced once and returned. In the host failure cases the first
layer action completed, the guarded register edit failed, and no third
action or continuation followed. The run retained the original stop.
`debug-controls` describes logical points and hooks. Use
`debug-layer-stack` for the active layer list.

The protected comparisons covered a five-byte instruction split 2+3
across backing pages and a four-byte relocation in two file fragments.
The two low-memory PAE cases used QEMU `54434b72` for both required
selectors. They matched the legacy reference's common instruction
sequence across 39 stops and the 32-stop suffix after restoration.
The legacy engine ran its own paging mode. On QEMU `77f3e5f4`
the reader on this branch rejected the observed bit 5 in the directory
pointer. A separate candidate branch tests that additional image.
The one protected-game case was part of the eight-case native-only
run. It checked two independent stopped captures at tic 5.

These decisions leave the retired MZ control mapping unavailable after
a fresh LE match. They do not establish high-bank PAE, unrestricted
protected control rights, identical callback timing, DMA visibility,
or checkpoint exchange between engines. Device coverage here is
limited to refusal of unsupported memory and page-table registration.

### DOS source and process review on December 28, 2026

The eight decisions cover the project startup adapter, verified entry and
exit, selected protected and V86 observations, the DESQview observation
method, and a snapshot, edit and rule tick on an authored guest counter.
The counter started at 7. After the guarded edit the guest copied 41,
and a single rule application produced exit 42. A separate owner-loss
case retired the live ranges without fabricating a DOS termination.

The [large MZ comparisons](DOS_QEMU_MZ_PROCESS_PAIR.md) check the file
extent, relocations, CPU entry and memory-block owner separately for both
engines. Two DOSBox-X profiles and QEMU also recovered a parent immediately
after a resident handler returned. All retained their own flags and the
still-zero marker. The next store produced BEEFh, then the parent exited 17.

The decision binds 19 test selections. Previously reviewed selections keep
their actual test revisions and package origins. The selected task, page and
source observations do not imply a permanent mapping. The project adapter
does not claim a wire-compatible startup reply. SYS execution, arbitrary
nested interrupts and general protected-mode clients remain open.

### Runtime RAM review on December 27, 2026

The three reviewed operations are `debug-bind-runtime-memory`,
`debug-runtime-memory` and `debug-write-runtime-memory`. Their [RAM
contract](QEMU_RUNTIME_MEMORY.md) requires explicit witnesses and a live
owner. The decision covers ordinary physical and unpaged linear RAM.
It grants no source, allocation, task or layer authority.

The current decision uses staged build `72fccdaa`. Both
DOSBox-X references agreed with QEMU on the Five Dice and Snake
observations and on a separate cooperative program's guarded edits.
Direct and restored JSON sessions ran persisted scripts. An independent
review verified all eight selections and their separate evidence.

The installed report reopens all three operations if a reviewed module
changes, disappears or is shadowed, or if the evidence is inconsistent.
The source audit also checks test files, helpers and inherited environment
profiles. Use `--require-current-reviews` to fail on stale sources. Runtime
inputs remain pinned to the configurations actually tested. The report
does not run or certify other binaries.

### Keyboard controls and host models on December 27, 2026

The installed `72fccdaa` selections support three additional contracts.

| Public operation | Reviewed behavior | Exclusions |
| --- | --- | --- |
| [`debug-macro`](QEMU_MACROS.md) | One admitted keyboard sequence, refusal before an impossible interval, direct and saved Five Dice effects, first-stop evidence in ATTT | Other input primitives and scene completion |
| [`debug-move`](QEMU_WITNESSED_MOVEMENT.md) | Held keys, arrival retained after release, RAM-based progress, obstacle detection and first keyboard interrupt | Geometry, maps, timed movement and a diagnostic image of failed movement |
| [`debug-proof-check`](QEMU_MODEL_PROOFS.md) | Positive and negative finite-width host predictions with solver, source, version and run provenance | Whether the caller's model describes the guest implementation |

An independent reviewer checked eight installed selections, including the
actual keyboard requests, guest observations and stop receipts. At `73b2768d`, the stable
DOSBox-X build passed 104 cases of a supplemental workflow run. Its Player
restart experiment failed because that build lacks instruction layers.
The required layers-capable reference passed all 105. The original failure
remains recorded. Host tests exercise deliberate loss of the owner and
uncertain dispatch. DOSBox-X may capture a diagnostic image on failed
movement. QEMU retains the stopped state and RAM observations instead.

The full report lists every current review under `surface_reviews.scopes`.
A whole-slice query returns the complete scopes covering that slice.
An exact surface lookup keeps the full index whether or not its slice is
also named. Witnesses, limits and method rows fit the default inline
reply for each filtered query. Current
method IDs, stale reviews, errors, campaigns and the switch decision remain
global. The command checks shared implementation files on every report. A changed test
helper or inherited environment profile also reopens the corresponding
review in the source audit.

### Checkpointed workspace review on December 27, 2026

Fourteen [workspace commands](DOS_FILE_LAYERS.md) are reviewed as native
additions on the pinned, single-CPU FreeDOS 1.4 component. They cover
sealed file status, lists and reads, staged edits, full process seals,
exclusive exports and keeps, attested output, the four provenance commands
and the two keep policy commands.

On staged build `72fccdaa`, the same six programs ran on QEMU and the
stable and layers builds of DOSBox-X. Two COM/MZ searches kept independent
directory cursors. Save updates, a temporary replacement, and a FreeCOM
copy and reopen produced the same guest-visible bytes. Four additional
controls using the layers build checked aliased handles and recovery after
a failed trial. Three fresh JSON servers exercised the public commands.

The independent review covers the checkpointed private FAT disk and
same-binary restoration. QEMU mounts D: and the legacy controls use
disposable C: trees. The checks compare visible behavior. They grant no
interchange of state files, cross-backend observer semantics, live sharing
or authority over arbitrary application saves. A separate offline Linux
ARM64 selection exercised fourteen workspace cases. That selection supplies
additional evidence only.

### Rewind, timelines and experiments on December 27, 2026

Independent review at `72fccdaa` covers nineteen [history methods](DOS_QEMU_MIGRATION.md#native-dos-checkpoint-histories)
across eight selections. Rewind restores the stopped CPU. Selective undo
remains frozen until full recovery. Timeline rewind restores key ownership
without a second press. The two trial arms recover the baseline even after
a candidate assertion fails. A conflicting stop in the last requested
interval leaves the receipt available and ends the script.

The paired reference uses the layers build. QEMU counts its root, while
DOSBox-X counts subsequent intervals. The guest data agrees. The engines
retain distinct state files, frame units and image bytes. The review covers
the admitted full, delta and private-file profiles on the recorded inputs.

### Coordinate clicks on December 27, 2026

The [three coordinate routes](DOS_QEMU_CONTROL_CLIENT.md#coordinate-clicks-and-interrupted-holds)
are reviewed at `72fccdaa` for the explicit `observed-int33` profile with
the pinned CuteMouse driver and real-mode 320×200 mode 13h. The guest
observed exactly one press and release per button for ordinary clicks
and when the script stopped during a press, hold or release. DOSBox-X
schedules the release. QEMU requires caller recovery while a held button
is still owned. Prepared disks have individual identities.

At `e3fe5676` the protected-memory case stopped at PSP validation on
the stable reference. The paged layers build passed it again at `72fccdaa`. This is a separate limitation
of the stable reference. The review leaves other drivers, modes, held-button
restore and application compatibility open.

### Staged decisions on December 27, 2026

The guest selections use `72fccdaa`. Two host suites were checked again
at `90a590cf` after their reporting assertions moved into the inventory
suite. Only tests changed. The 1,047 installed files across the three
packages were identical. Their host records identify the second build.
Several decisions rely on the same run. Adding their test totals would
double count those cases.

| Reviewed operations | What the guests and clients established | Limits |
| --- | --- | --- |
| Five trace operations | The three-event count stop and eight-event breakpoint stop retain different reasons. Revisited instructions keep both encodings. Replacement owners reject the original cursors. | Live reads check source identity. The stopped cache is historical after process exit. Cleanup can stop the original producer after source loss. Pre-dispatch breakpoint bytes, unknown context and retirement remain unknown. |
| Sixteen clock and physical input operations | Two BIOS ticks measured 110 ms on each reference and QEMU. Interrupted Ctrl+A preserved two initial edges. Both routes reached four after recovery and twelve overall, with four BIOS words. An early breakpoint prevented another memory-rule tick. | QEMU required two caller releases. DOSBox-X finished its scheduled releases. Queueing by itself proves no guest consumption. The reviewed driver and timing profiles remain bounded. |
| Nine frame operations | The same Shift+A reached the BIOS once. The two references and QEMU agreed on initial, partial and completed redraws. Replacement owners restored a retained image, rejected stale access and reproduced the next image. | A completed raster can contain unfinished application drawing. Frame numbers are local to the producer. In the default scanline comparison QEMU uses phase 0 and DOSBox-X phase 1. The review establishes neither atomic CPU and image capture nor general display timing. |
| Screenshot hooks | Passive policy storage stays separate from explicit capture preparation. A breakpoint interrupted preparation before PNG creation. A later cleanup failure preserved a completed PNG. Three fresh controller pairs checked mode 13h, VGA planar and banked VBE, including the file cursor and keyboard word. | Snake changed video configuration during redraw. The caller resumed without another key and observed the new stream. The playfield matched, with different software pointer and full-raster observations. |
| Cooperative block services | The authored COM used the original, selected and cancelled outcomes. Two sessions kept independent requests. Restoring a partial join required new work. A committed reply survived restoration. Two regions accumulated 13 and 28 and displayed the total 41. | One active request per session, one guest reply slot, scalar score and CP437 text. This QEMU addition covers cooperating COM programs. DOSBox-X has no matching protocol. Its controls are the original guest calculation and the independent lab checks. Protected mode, other response types and general program substitution remain open. |

Three unsuccessful attempts remain part of these decisions.

- DOSBox-X stable reached the requested movement threshold, then used
  659 ms of guest time for a 500 ms cleanup allowance. Its last sample
  preceded cleanup, so release remained unknown. It settled in 254 ms
  in isolation. Layers took 290 ms and QEMU took 125 ms on both attempts.
- A register read refused a changed session before a workspace breakpoint.
  The session ended with no kept file. Its exact trigger remains unknown.
  The identical 60-case selection passed in isolation.
- A QEMU cursor observation reached its deadline before the next read
  after five motions. No click occurred. The unchanged three-case
  selection passed in isolation and with the layers build. This leaves
  timing under load unproven.

### Checkpoints and Anchor Stones on December 28, 2026

The [checkpoint contract](DOS_QEMU_PARITY_WORK.json) covers four public
commands and the local `state.save` and `state.load` calls. Independent
review reconciled 19 selections across 26 runs. The guest and host results
identify their actual packages at `72fccdaa`, `90925f4c` and `92fe01a7`.
The Snake client test first committed at `92fe01a7` used the earlier
`90925f4c` installation. The audit checks the installed implementations
and test files shared between these builds.

- Both directions through the state and Anchor Stone aliases completed
  19 saved-script steps each, persisted through a fresh owner and checked
  rewind against a canary. The anchor-to-state route also checked its JSON
  export. The paired clients resumed at counter 4661 and restored an open
  file at byte 2, where the next read returned `CD`.
- The original input receipts required strict exit observation. Both
  DOSBox-X references and QEMU returned 37 after a cold restore, with
  key byte 107 and marker 165. In the nested process case, QEMU's initial
  DS differed from the child's PSP at the timed sample. Both engines
  matched at the host interrupt. The later save used a verified child
  entry. Restoring it preserved the parent PSP, child exit 37, parent
  marker `0xbeef` and parent exit 17. Resident handler continuation also
  matched at both checkpoint sites.
- Snake consumed the queued turn once, advancing from tick 4 to 5 with
  score 1. The DOSBox-X receiver was already in Mode 13h. The matched
  playfield and direction observations coexist with different rendered
  RGB hashes. Foreign and stale restores refused before publishing a
  replacement. Each engine retains its own state format.
- The optional synchronous IDE read path recorded zero retries on all
  nine reads. The default path recorded retries on each. Six cross-mode
  restores refused and two matching restores succeeded. Both directions
  between the two QEMU 10.0.13 images refused before constructing a
  replacement, despite the shared launcher and version. The optional
  mode remains separate from the default.

Raw, owned-machine, DOS process and protected-mode checkpoint authority
stay distinct. Restoring a VM does not imply host-file recovery. The
earlier workspace register refusal remains in the record. Additional
combinations of devices and programs still need evidence.

### Scene, spatial and workflow methods on December 28, 2026

The thirteen methods cover explicit scene predicates, bounded waits and
actions, the tested spatial policies, and pinned workflow and text
adapters. Independent review matched 18 runs to 17 selections. Earlier
renderer, mouse, history and legacy observations use `72fccdaa`. The
main guest observations use `92fe01a7`. Ten skipped cases from the
initial host run passed with emulator switches enabled. The complete
1,130-case host selection at `7b0fa0ec` excludes only the discovery
assertion relocated to the inventory suite.

- The three supervised selections recorded 13 cases and 14 guest owners.
  Immediate readiness used no interval. The timeout used four intervals
  and 20 ms of guest time with no overshoot. Breakpoints, watchpoints,
  exit and resident termination remained distinguishable. Replacement
  invalidated the old RAM witness. The frame case checked three samples
  and stopped after one mismatch poll at the breakpoint.
- A completed action sent one make and one break and reached position
  one. The interrupted action retained the outstanding release after one
  make, with the effect unresolved. An explicit popup recovery produced
  four edges in total. Simultaneous alternative handlers sent none.
- Both references confirmed five tic-tac-toe Player moves. The original
  QEMU-only game selection separately observed a restored Five Dice score
  of 37 and a changed Snake playfield after continuation.

Fair play stays latched across an older restore. Assisted placement is
qualified only for the witnessed placement. Story guards, multi-field
placement, room transitions, general dialogs, workflow popup handling,
automatic replay and general timing equivalence remain open. Neither
review closes a compatibility campaign or changes backend selection.

### Stopped macOS display on December 28, 2026

The explicit native window and the local preview are reviewed for
manual refresh at a stopped guest. The AppKit helper verifies its own
on-screen window and backing RGB before reporting success. It cannot
become the key or main window and has no path for sending guest input.
An unconfirmed presentation refuses before publishing the session.

The new panel test at `0cf79af9` ran against the `17cf9300` installation.
One window followed 24 alternating guest changes. Both distinct images
matched separate captures, and each refresh preserved registers, guest
time, epoch and counter. The panel test also exercised local input
filtering and three nonactivating resize and show/hide cycles. The
separate loopback tests covered revocation and fresh preview ownership
after both idle and active video restore.

The legacy selection uses the layers-capable DOSBox-X reference and
two SDL guard sources from the checkout. macOS ran 51 checks. Its single
Linux-only skip ran in an offline Linux ARM64 installation of the same
wheels and confirmed refusal before launch without a display. This
leaves continuous playback, prolonged window-manager changes, forced
focus, full compositor output and other desktop platforms open.

### Installed local clients on December 28, 2026

The [consumer group](DOS_QEMU_PARITY_WORK.json) uses 21 selections.
The main product is the local `a42eae43` build. The controller tests
and their assembler requirement were corrected through `82b9a2c6`.
The paired console selection uses the updated plan at `902a8c88`.
Earlier, matching checkpoint, display, mouse and workflow runs retain
their original package and test identities.

- A real JSON server inspected the original tic-tac-toe program and
  saved after turn four. A second server refused the stale run, restored
  the checkpoint, won on turn five, reset and exited normally. The
  source stayed unchanged. Three separate host and Player pairs completed
  five moves. The IDA-compatible protocol tests used the local client.
- The installed `fdisbull-dos` command and its module entry point passed
  the same CP437 argument bytes, including the accented filename and
  spaces. An authored guest returned the expected checksum 197.
- A host control fixture lacking the virtual-clock extension produced one
  attempted QEMU launch and an explicit refusal. The project had no
  residual run. A separate live case discarded one input acknowledgement.
  Its owner closed with one uncertain dispatch and no inferred consumption.
  The next DOSBox-X launch required an explicit choice.
- The private offline installation verified the three distributions,
  Player continuation and solver checks. Its FreeDOS file and keyboard
  cases reaped six owners. Replaying the saved keyboard state produced
  separate red and green guest images. The Z controller exercised
  measured samples, interrupted input and observed mouse edges.

The [paired recovery selections](QEMU_INDEPENDENT_GAMES.md) require a
reference with the guest-stack console wait. The older reference changed
to 40 columns after the restored winning input. All six observations
stayed at 80 columns with the selected combined build. The retained
0.34.1 Linux executable showed the edited exit operand in the restored
process without confirming that process's exit. External desktop clients,
published kits and other platforms remain outside the review.

### Cold restoration and original games on December 28, 2026

Two local reviews combine exact earlier decisions with additional installed
runs. The cold review covers 41 selections and the game review covers 23.
A linked result keeps its original test, reference and runtime identities.
The source audit checks the inherited inputs, test helpers and selection
arguments. Both source and installed checks require the same supplying
decisions and the same product modules. A changed dependency reopens the
affected campaign.

The [native game cases](DOS_QEMU_NATIVE_GAME_GATES.md) compare the saved
frame, CPU and 64 stack bytes at restore. The next shot changed 50 rounds
to 49 in each continuation. After 700 ms the ordinary clock-selected case
had matching pixels, input and game tick but different CPU fields. One
shared arrival differed in BIOS ticks. The final matched state was 464,640 ns
and 3,630 instructions apart. The ordinary leveltime cut matched at all 18
arrivals. A separate synchronous PIO producer matched at all 23 and 18
arrivals for the two cuts. These are measurements on those paths only.

The selected SB16 and OPL cases cover the PCM prefix and future, DMA,
timers, IRQ state, a draining voice and mixer history. The paired tones
have a 440 Hz OPL signal and separate 500 and 800 Hz stereo signals.
Default QEMU capture mixed both channels to mono. Explicit 16-bit stereo
retained them at 32 kHz. The reference recorded at 48 kHz. Sample equality,
general music fidelity and deterministic file-close latency remain open.

The paired game cases include Tic-Tac-Toe, Five Dice and Snake. The
[December 7 decision](DECISION_qemu-parity-gates-2026-12-07.md) keeps Doom
native-only. A physical left button produced 50, 50, 49 and 49 rounds
across equal control and input windows. Music was off in that case. A
separate keyboard shot produced a pistol correlation of 0.939 versus
0.134 without input, followed by a normal return to DOS. Two existing
saves loaded in QEMU. These checks establish neither conversion of machine
state between engines nor general bidirectional save compatibility.

### QEMM and JemmEx on December 28, 2026

The [memory-manager review](DOS_QEMU_VENDOR_GUESTS.md#scope-of-the-local-v86-review)
covers the two pinned boot profiles at V86 stops. Both recovered open files,
EMS mappings, XMS data and device input. Each refused the other manager's
checkpoint before changing the active application. The review checks
application state and guest-visible results. Flat protected clients on the two
vendor disks and general device timing remain outside this decision.

### DESQview task switching on December 28, 2026

The [DESQview 2.8 review](DOS_QEMU_VENDOR_GUESTS.md#scope-of-the-local-desqview-review)
covers the selected 32 MiB layout. Seven selections include the two-window
monitor, task relocation under memory pressure, two applications and separate
supporting checks. The three private scenarios passed from both the checkout
and the installed development wheels. The review retains three earlier input
failures and the observation gaps. It covers identity at the checked stops.
It does not extend to continuous residency, other memory managers or general
hardware compatibility.

### Local fallback campaign on December 28, 2026

The first reviewed compatibility campaign covers **explicit local
fallback**. The default remains `dosbox`, and `dosbox-qemu` remains an
explicit alternative. No client automatically switches engines or retries
an uncertain action. Each remaining campaign has a separate decision.

The assessment binds eleven selections to the installed development
packages, the [console profile](QEMU_INDEPENDENT_GAMES.md) at `902a8c88`,
and the checkpoint, trace, display and consumer reviews. The rechecked
Linux-only display refusal accounts for the single platform-specific
macOS skip. A changed implementation, missing selection, altered
acceptance condition or different reference reopens the decision.

The authored program exercised two different interruption paths. A stop
cancelled an unsent input and required explicit resolution. In the other
case one real keyboard dispatch lost its acknowledgement. The owner
closed with delivery unknown. No automatic second request was made.
A separately selected DOSBox-X process refused the foreign checkpoint
and completed its own run with exit 37. All four owners closed.

In the paired core checks, the initial MZ stack word differed. Both
resident child results and the two device initialization records agreed.
The optional Linux guest used 4,096 MiB. Its first process exited 42. On
the retained 0.34.1 Linux backend the derived receiver reached the
instruction requesting exit 37 without a verified process binding.
That earlier strict failure remains visible. The campaign does not
establish published-kit compatibility, Windows qualification or permission
to remove the fallback.

### Windows shared-core regression on December 28, 2026

The common-package decision at `d789393a` covers both complete profiles. PE32
passed 18 application checks. Win16 passed 21 host checks, the full GUI
route and the separate checkpoint case. Both applications used the same
three wheels. The review binds the 158 loaded Python files and five guest
resources. The source audit also checks both selections and their tests.

Win16 used a [single 18-second readiness interval](WINDOWS_ORIGINAL_RUNTIME_BRIDGE.md).
It reached the first painted observation, verified focus, N and reset, and
replayed N through a named scene. OS delivery counts progressed through
3, 3, 5, 7 and 9. The checkpoint exercise rejected a different CPU count
and verified the same first jump in session and after reopening. All six
owners across PE32 and Win16 were reaped. This pass leaves the cause and
frequency of the prior guest stops unresolved.

The previous PE32 and Win16 decision at
`65619158` and `2cef9fa8` covered an earlier implementation. The
[campaign record](DOS_QEMU_PARITY_WORK.json) preserves that review and
separates the subsequent observations.

PE32 at `50dc7351` passed its 18 application checks, including named scenes,
spectator mode and fresh-session replay. A single click committed before the
visible change, which appeared after another 250 ms without input. Both VM
owners were reaped.

Win16 at `50dc7351` reached the four expected startup events and then
stopped on an unexpected guest exception before the first painted window.
An earlier exception at `65619158` occurred after focus. The revised
`5757978e` test keeps each startup interval within one wait allowance.
It verified a painted client, focus and one physical N and R, with delivery
counts of 3, 3, 5 and 7. The subsequent named action stopped before its
outcome. All three failures have matching guest exception locations. Their
cause remains unresolved.

PE32 passed all 18 checks again at both `0f8c8c2f` and `f73bdca2`. The
second build used the corrected guest wait and host deadline handling.
Win16 stopped after the first verified pause on each build. The first
client was visible but unpainted. The second was unavailable. Neither run
reached focus or sent a key. The clock fix alone did not resolve the stop.

The two latest runs preserved the stop and terminated their owners. Each
left the final checkpoint test unrun in that selection. A separate checkpoint
test cannot qualify the interrupted GUI sequence. Neither Windows profile
qualifies a DOS operation.

The host verification at `7db1e20d` adds separate evidence for each
pause in the named action. A successful continuation now requires two
additional OS keyboard deliveries, an idle queue and the same window
as the original client. Simulated sessions verify refusal of a reused
pause and a missing delivery. An exception preserves the first stop
without a further keyboard read.

For each N, R and named N the test also compares the two requested scan
events and the 80 ms schedule with the last idle queue before accepting
a continuation. It records the host interval from the acknowledgment to
the first run or slice request. This interval excludes guest execution.
Earlier successful receipts lack that measurement, so they cannot
establish whether the gap contributed to the failure. These additional
checks have only been evaluated on the host.

### Public routes

The December 27 integration audit found a callable method on
`QemuDOSProcessSession` for each of the 85 public routes. All remain partial.
The [workflow gates](QEMU_WORKFLOW_GATES.md) describe eight newly connected
routes, their input and recovery constraints, and the real-game text check.

- Native checkpoint rewind, selected CPU/RAM undo, renderer timelines,
  comparative trials, RAM/fetch layers, hooks and fourteen workspace services
  already have bounded implementations and existing native tests. Their next
  work is contract composition and qualification, not a fresh port.
- Protected LE admission, stopped source binding, trace/event identity and
  separate LE checkpoint/capture histories exist. They do not recreate the old
  MZ allocation authority. The three [runtime RAM routes](QEMU_RUNTIME_MEMORY.md)
  now supply explicit ordinary physical or observed unpaged linear witnesses
  with their own owner/epoch and write guards.
- [Observed scene clicks](QEMU_SCENE_INTERACTION.md) require exact retained
  frames. Optional bounded CuteMouse travel rechecks readiness after every
  packet. [Saved scripts](QEMU_SCENE_SCRIPTS.md) now compose the eight
  scene, map, text and workflow routes with explicit restrictions.
- [Spectator controls](QEMU_SPECTATOR.md) offer a native macOS window for
  stopped COM/MZ display surfaces and a separate loopback preview for
  retained source rasters. Both require explicit refresh.
- [Memory services](DOS_QEMU_MEMORY_SERVICES.md) cover selected HimemX,
  JemmEx, HIMEM.SYS and EMM386 configurations. Additional hardware and
  driver combinations require their own checks.
- The independently reviewed [bounded macro adapter](QEMU_MACROS.md) now
  composes admitted native input, run, wait and observation primitives while
  preserving held-key ownership and incomplete stops. The [host proof adapter](QEMU_MODEL_PROOFS.md) now checks caller-supplied
  finite-width models with run provenance and no guest effects. The
  [witnessed movement adapter](QEMU_WITNESSED_MOVEMENT.md) now composes held keys,
  explicit runtime RAM predicates and native virtual time. Richer movement,
  workflow composition and fresh-frame screenshot hooks remain open. Macro route
  availability does not qualify their separate contracts. The
  [integrated native evidence](evidence/qemu-macros-runtime-memory-2026-11-18/README.md)
  covers two macro and two runtime-memory cases without native skips.
- The [host spatial policy](QEMU_SPATIAL_POLICY.md) now preserves the shared
  voluntary mode and irreversible fair-play latch through actual native owner
  replacement. Physical map actions and assisted placement check that policy
  separately from their required guest evidence.
- The [explicit stereo capture evidence](evidence/qemu-stereo-capture-2026-11-18/README.md)
  records nine native cases on macOS and nine on Linux, including paired
  asymmetric tones, hot/cold futures and malformed core4 refusal. General
  audio fidelity and real-game composition remain separate obligations.
- Original [Ultimate Doom](evidence/qemu-doom-stereo-2026-11-18/README.md),
  [TNT and Plutonia](evidence/qemu-final-doom-stereo-2026-11-18/README.md)
  now have paired installed-DOSBox/QEMU boot and firing observations, plus exact
  QEMU hot/cold 600 ms machine/audio futures. Their frozen producer still has
  the separately reproduced single-cycle stereo length bug. These bounded
  game receipts do not qualify audio fidelity or the full real-game campaign.
- The existing paired Tic-Tac-Toe file now covers full rounds, recovery/replay,
  reset and guest exit. Original Five Dice and Snake add source-assisted
  complete-game/RNG and keyboard/growth/clock/exit witnesses. The local
  reviews above bind the specific vendor, game and fallback results.
  The Windows decision is limited to the two reviewed applications.

Run the affected existing test groups first, implement each blocked primitive
with an independent guest oracle, then run its compound consumers and the seven
campaigns. Reuse a fresh receipt across surfaces only when its assertions cover
each contract. Do not promote a row from a method count, a historical receipt or
an aggregate passing-test total.

## What exists at the starting revision

[`QemuMachine` and `MachineContext`](../src/fdisbull/qemu_machine.py) already
own an offline QEMU machine and provide stopped register/RAM access, guarded
edits, execution breakpoints, data watchpoints, bounded run/step, stopped-boundary
traces and stored-display PNG capture. Native machine memory searches,
page-mapping observation and QEMM/DESQview report ingestion also exist. The
project-bound launcher accepts an original raw x86 boot image. It does not
launch a project COM/MZ at its DOS entry point.

The subsequent process slice now provides that path through
`QemuDOSProcessSession`: an original COM/MZ project, a separately identified
DOS boot disk, preserved startup/configuration, real EXEC loading, verified
PSP/MCB/source bytes and native entry. `debug-dos-process` reports lifecycle;
verified parent return distinguishes selected-process exit and TSR residency.
This is partial native availability, with real-mode entry and explicit machine
address controls. It does not promote driver/task/V86 or whole-game parity.
See the maintained [handoff log](DOS_QEMU_HANDOFF.md) for dated execution evidence.

The checkpoint slice now has an explicit raw-machine QCOW2 profile. It saves
the stopped machine and private guest disk and restores them in a fresh QEMU
process. The authored witnesses compare CPU, RAM and guest-written sectors,
reopen the project, and check stale memory plan/rule refusal. Source-bound DOS
process restore, instrumented profiles, state forks and history consumers
remain unqualified; the checkpoint rows are partial.

The separate native-only [owned-machine recovery contract](DOS_OWNED_MACHINE_CHECKPOINTS.md)
now has [bounded original-Doom hot/cross-host/exit evidence](evidence/qemu-owned-machine-recovery-2026-11-14/README.md).
It deliberately retires source authority and does not advance the stronger
source-bound checkpoint/history rows or the default/removal gates.
The opt-in `rebind_protected_source=True` load option performs a fresh stopped
LE admission after machine recovery. It never restores the old handle or MZ
allocation authority. The separate
[LE checkpoint and stopped-capture history](DOS_LE_SOURCE_CHECKPOINTS.md) now
persists and revalidates that LE relation. Ordinary MZ histories, trials/undo and
the default/removal gates retain their distinct qualification requirements.

The trace slice adds source-bound stopped observations and `trace-until` to
the original COM/MZ process adapter, plus persistent event-search integration.
Runtime bytes and canonical relocated source sites are kept distinct. Native
fault/REP witnesses corrected the earlier unconditional completion wording:
ordinary GDB stops do not prove instruction retirement. Initial-module and
epoch qualification is partial availability; live overlays, protected/V86
process mapping, input-to-source-trace causality and whole-game timing remain unqualified.

The clock/input slice now adds an explicit fixed-icount profile, machine-owned
keyboard and relative PS/2 mouse leases, a bounded Python queue dispatched once
during GDB continue, and stopped PNG/CPU/clock brackets. Independent DOS BIOS
and IRQ witnesses distinguish acceptance, consumption and later drawing.
The optional virtual-clock extension now has native timer budgets and retained
completed renderer publications. A separate explicit PC-speaker profile captures
bounded PCM output with callback timestamps. These operations have Python,
retained JSON and saved-script routes. A renderer ID is not a guest frame;
concatenated PCM duration is not elapsed guest time. Generic guest milliseconds,
completed guest frames, broader sound devices, coordinate clicks, guest text
consumption/layout and pixel/INT33 mouse semantics remain open. The separate opt-in
[host clock controller](DOS_QEMU_TIMING.md) now maps native virtual time to
host elapsed time at explicit cooperation points.

The optional retrace API 1 extension adds passive `retrace_observe()` under
`qemu_clock='virtual', qemu_retrace='precise'`. It pins the selected standard
PCI VGA model and reports its stopped virtual phase with a timing generation
that records guest-write changes, including unobserved A-to-B-to-A transitions.
Unsupported legacy timing or VBE returns an explicit reason without a phase.
The generation is not a full video-mode identity; vertical retrace is not the
whole vertical blank interval, a renderer publication or a completed guest frame.
The separate `retrace_wait()` composes this model with one native timer budget
and validates the exact next transition window. It refuses unsupported timing
and preserves timing changes, missed edges and earlier/coincident stops without
retry. No full-frame or frame-edge input parity is implied. The native profile
is opt-in. The retrace requirements remain open.

`clock_sync_start/observe/step/stop` bind a fixed 1:1 mapping with persistent
host/native anchors. All host elapsed time since start counts; actual guest
progress and prior overshoot are subtracted. One explicit step chooses at most
one bounded native catch-up or host-only sleep. Excess drift or another observed
stop latches the mapping until explicit stop/start. JSON and saved scripts use
the same capability, parameter, transaction and deadline checks. There is no
background controller, automatic rebase, input replay or media resampling.
See the [timing contract](DOS_QEMU_TIMING.md) for receipt and state semantics.

The optional input API 1 extension now schedules one owned keyboard/relative
PS/2 batch on `QEMU_CLOCK_VIRTUAL`. Its patch applies after the current clock
and media patches. `input_schedule(delta_ns)` passively arms the pending batch;
`input_schedule_observe()` reads its retained receipt. One later explicit
bounded `run()` or `clock_advance()` owns the attempt. The first stop cancels an
unfired timer and requires explicit reschedule or `input_cancel_pending()`;
pending stops and reached/equal clock-budget deadlines win regardless of timer
insertion order. Dispatched holds still need an explicit release. No transition
is replayed after an uncertain result.

`virtual_input_schedule` is advertised only for the admitted virtual profile
and discovered native commands. `timed_input`, `guest_time_control` and
`completed_guest_frames` remain false. A dispatch timestamp proves PS/2 handler
callbacks and their final sync, while FIFO acceptance, guest consumption and
frame recognition remain unknown. This new seam does not qualify the legacy
`guest_ms`, timed press/type, frame-edge or pixel/INT33 contracts. Native bounds
are 256 events per batch, one edge per ordinary mouse button, relative values
-32767..32767, delay 1..60,000,000,000 ns and 4096 successful tokens per process.
Reset/profile loss invalidates the scheduler; migration stays blocked after
the first successful arm. See the [workflow guide](DOS_QEMU_MIGRATION.md#schedule-one-physical-input-batch-on-virtual-time)
and [native patch contract](../native/qemu-input/README.md).

The optional fifth [retrace-input patch](../native/qemu-input-retrace/README.md)
adds `retrace_input_schedule` and `input_schedule_retrace(edge='enter'|'exit')`.
It arms the same pending batch for the strictly next modeled transition and
checks the pinned timing generation/window in the native callback. Timing
changes, including unseen ABA writes, or a missed window cancel before delivery
and require explicit resolution. Stops and equal clock deadlines retain
precedence. The immutable callback snapshot qualifies native PS/2 callback
phase only; guest consumption, full VBlank, completed frames and legacy
frame-edge parity remain open. The ordinary delta scheduler and older native
patch chains retain their existing capability boundary.

The optional sixth [keyboard-press patch](../native/qemu-keyboard-press/README.md)
adds `virtual_keyboard_press` through the existing press API, JSON and script
routes. One passive chord has 2..8 edges, 2 ms modifier spacing and a main hold
of 1..1000 ms. Every next native deadline derives from the preceding actual
callback. First-stop cancellation retains the proven prefix and any held leases;
explicit suffix cancellation and explicit release are required before recovery.
No partial replay or conversion to ordinary/retrace batch scheduling is admitted.
The general `timed_input` flag stays false; coordinate clicks remain open.

The optional seventh [keyboard-type patch](../native/qemu-keyboard-type/README.md)
adds `virtual_keyboard_type` through the existing text API, JSON and script
routes. One passive plan accepts 1..64 printable US-layout ASCII characters,
CR, LF and Tab. Each character gets its own key/Shift lifetimes. The first
edge of every later character waits `gap_ms + 2 ms` from the preceding final
release; there is no trailing gap timer. Future lease reservations stay outside
the active held-key ledger, so the 256-edge and 64-active-lease bounds remain.
The same per-edge stop precedence, delivered-prefix evidence and explicit
suffix cancellation/release policy apply. Guest layout, lock state and generic
text consumption remain unqualified.

The optional eighth [mouse-click patch](../native/qemu-mouse-click/README.md)
adds `virtual_mouse_click` and the QEMU-only
`mouse_button_click(button='left', *, hold_ms=80)`, JSON
`debug-mouse-button-click` and script `mouse.button-click`. The capability
requires explicit virtual clock plus the native clock/input commands,
`input-send-event` and `x-fdisbull-arm-mouse-click`; precise retrace is
unnecessary. Older seven-patch builds keep their physical/keyboard capabilities
and refuse the new helper.

One stopped empty-queue/no-held-lease arm prepares two separate button batches
and syncs: down after 2 ms, release 1..1000 ms after the actual down callback.
The caller chooses bounded execution or one explicit clock-sync step. Stop or
equal-budget precedence can cancel the suffix and retain an owned hold, which
requires explicit suffix cancellation and release. No movement is requested;
prior accumulators, external button state, disabled/remote mode and FIFO
capacity remain unnormalized. Callback/sync evidence does not establish device
acceptance, guest consumption or cursor position. This narrowly extends the
physical `input.mouse.button` route. Separately, `input.mouse.click`,
`debug-click` and `debug-click-frame` have an opt-in `delivery=observed-int33`
path for retained source-raster coordinates, verified target motion and
observed press/hold/release. These routes remain partial: other DOS drivers,
modes and legacy behavior are unqualified. General `timed_input`,
`absolute_mouse`, `guest_time_control` and `completed_guest_frames` remain
false.

Virtual-profile COM/MZ source traces now retain stable stopped clock brackets
under `source_trace_clock`. A `virtual-time-range` predicate binds the exact run,
host epoch and native epoch with half-open nanosecond bounds. Retrospective
query rows, final endpoint clocks and search witnesses preserve that evidence
across project reopening; candidate source-site identities remain independent
of time. Live and saved-script requests refuse foreign or unsupported clocks
before execution. This joins source observations to input/media timestamps;
input causation, natural stepped-instruction latency, legacy guest milliseconds
and completed guest frames remain unqualified. No default-promotion row is
qualified by this narrower clock evidence.

[`dosbox-qemu`](../src/fdisbull/dos_qemu.py) is a different backend: it runs
DOSBox as a Linux process inside QEMU and forwards the DOSBox protocol. Its
`dos-cpu` context and outer `machine` context are different CPUs. Passing its
tests does not establish native DOS-on-QEMU compatibility.

The audited DOSBox surface comprises **37 backend RPC methods** and **85
public debugger route names** resolving on `DebugSession`. Two of those public
routes intentionally refuse direct DOS writes. Counting names alone is
insufficient: inherited methods can still reject the selected backend, and
apparently similar operations can have different timing, state or address
semantics.

Together with the twenty-three extra surfaces, the inventory has 145
default-switch rows. Five bounded reviews cover 42 of them. Each legacy
consumer and compatibility campaign requires its own evidence. DOSBox remains the default
and both DOSBox selectors remain available.

The ninth optional native extension adds `renderer_probe` through
`display_probe(points, *, window=None, update_id=None, timeout_ms=1000)`, JSON
`debug-display-probe` and script `display-probe`. It samples zero through 256
ordered RGB coordinates from the existing private retained renderer publication,
with exact optional window/update guards and unchanged stopped clock brackets.
It creates no screenshot artifact, refresh, guest execution or input. Both
expected identity fields are required together because update IDs restart per
window. Strict arguments validate before admission; script literals validate
before earlier effects and resolved values validate again. One intersected host
deadline covers I/O and persistence. Invalid native evidence or failed/late
persistence closes with available evidence and no retry.

This adds a sparse renderer observation prerequisite. `debug-frame-probe` also
has a partial retained-source-raster route through the QEMU frame contract,
which supplies session/mode/frame identity for RGB samples; `video.probe` and
its broader legacy mode/frame/state contract remain open. Coordinate clicks,
INT33 mapping beyond the opt-in observed path, application readiness and
completed guest frames remain separate. Full pixel hashes still come from
`capture_display()`. The broader renderer requirements remain open.

The bounded [public DESQview raw-checkpoint witness](DOS_QEMU_HANDOFF.md#public-desqview-checkpoints-and-fresh-physical-qualification-2026-11-14) now composes an attached automatic observer with standard raw save/load. Save suspends only its verified native control while paused; restore replaces the owner/epoch and requires fresh snapshot/certificate authority. Two original-guest endpoint pairs and eleven preservation cases passed locally. User/hook breakpoints, active raw layers, pending lifecycle stops and unreleased input still refuse. The original selected RAM window was unchanged before restore, so this is saved-window preservation; changed-RAM recovery has separate authored witnesses. Broader parity and default-switch gates remain open.

## Dependency-ordered slices

| Slice | Transfer | Acceptance boundary |
| --- | --- | --- |
| Core | Owned process/transport, selection, capabilities, stop/run/step, CPU state, physical/virtual RAM, break/watchpoints | Bounded failure and cleanup; stopped observations; guarded mutation; unchanged source image; explicit capability refusals |
| DOS process | Actual DOS boot, COM/MZ launch, relocation/source binding, PSP/parent identity, drivers and task/page context | Original entry bytes and registers; child exit versus selected process exit; TSR versus normal exit; observed protected/v86 context |
| Trace and events | Instruction observations, register/event searches, predicate stops, code-region transitions | Declared fetch/completion semantics; IRQ, exception, REP and DOS callback cases; incomplete intervals remain unknown |
| Clock, media and input | Guest-time budgets, completed-frame capture, pixel probes, keyboard/mouse, physical frame inputs | Separate guest and host clocks; frame/mode/revision identity; consumed input and release evidence; no stale-frame substitution |
| Checkpoints | Native states, Anchor Stones, restore epochs and disk policy | Complete CPU/device/clock state; admitted disk/file identities; cold-session restore; pending-input policy; close on uncertain restoration |
| Layers and hooks | RAM/fetch views, priority/selection, live code, hooks and later block-service integration | Guarded transitions; separate data/fetch views; translation-cache coherence; self-modification; explicit effect ownership |
| Histories | Rewind, CPU/RAM deltas, frame timeline, baseline/layer experiments | Correct boundary identity; unrecorded-mutation invalidation; partial-state freeze and recovery; bounded storage and restored input ownership |
| Workflows | Scenes, macros, movement, spatial policy, text/player workflows and endpoint consumers | Their real frame/input/state dependencies qualify first; run source-bound scenarios and compare declared observables |
| Qualification | Driver/game matrix, Windows regressions, default selection and fallback rehearsal | Real OS and workload evidence in addition to authored snippets; retained selectable DOSBox; no unsupported parity claim |

The slices describe dependencies rather than requiring every file in one slice
to land in a single commit. Display observation can begin before input, for
example, while full frame-timeline acceptance must wait for input and native
checkpoints. A working low-level operation does not automatically qualify its
compound consumers.

## Complete backend RPC ledger

The table covers the complete pinned stable and layers server sources.
`layers.configure` requires the layers profile. The offline source census
reconstructs both servers, validates their hashes and reconciles known-method
declarations with exact dispatch and explicitly reviewed prefix fallbacks.
Host consumer calls are checked separately. Neither census is runtime
qualification.

| RPC methods | Slice | Existing native seam and remaining distinction |
| --- | --- | --- |
| `agent.capabilities` | Core | Machine capability metadata exists; advertise only implemented, admitted operations and distinguish availability from qualification |
| `debug.output.read` | Core | [Local diagnostic records](DOS_QEMU_CONTROL_CLIENT.md#stopped-diagnostics) use a per-VM ring of 1,024 rows with `out-N` cursors and expiry. `debug-diagnostics` separately pages process-log bytes. |
| `debugger.execute_command` | Core | The stopped local client supports `HELP`, `CPU` and `PIC`, retains unparsed text and reports the observed GDT. Remote and parsed-register compatibility remain unqualified. |
| `session.start` | DOS process | Native COM/MZ adapter now uses actual DOS EXEC, verifies PSP/MCB, ordered relocations and exact loader writes, then stops at entry; protected/V86 and full DOSBox launch parity remain unqualified |
| `session.status`, `session.stop` | Core / DOS process | [Local status](DOS_QEMU_CONTROL_CLIENT.md) distinguishes process exit from stopped or closed VM state. [Scoped shutdown](QEMU_EXECUTION_RPC.md#stop-the-owned-dos-machine) closes the owned machine and preserves already observed exit evidence. Program-only termination remains open. |
| `execution.continue`, `execution.pause`, `execution.step`, `execution.wait` | Core | [Local DOS process RPCs](QEMU_EXECUTION_RPC.md) support one continue/pause pair, bounded polling and one synchronous into/over stop. Counted steps remain a separate native API. Guest-time, full register and reply schemas remain open |
| `execution.timing` | Clock, media and input | [Stopped client](DOS_QEMU_CONTROL_CLIENT.md#stopped-guest-time) reads virtual nanoseconds, epoch and whole milliseconds. `clock_advance` retains requested, fired and stopped times. Speed control, cycle settings and exact-cutoff parity remain open. |
| `state.get_registers`, `state.set_register` | Core | [Register RPC](DOS_QEMU_REGISTER_RPC.md) with observed widths and controls in real mode and selected QEMM V86 or flat protected stops. The setter supports one full general register in unpaged real mode. |
| `memory.read`, `memory.write` | Core / DOS process | [Stopped conventional RAM RPC](QEMU_MEMORY_RPC.md) supports segmented, linear and physical reads. Selected QEMM virtual reads verify 4 KiB translations and physical bytes. Protected stops refuse segmented reads. Guarded writes remain restricted to unpaged real mode. |
| `breakpoints.create`, `breakpoints.delete`, `breakpoints.list` | Core / Trace and events | [Real-mode execution and single-byte data controls](QEMU_DOS_BREAKPOINT_RPC.md) retain the requested address and process lifetime. Execution can stop once. One-shot data requests and wider watches through the client remain open. |
| `trace.start`, `trace.read`, `trace.stop` | Trace and events | [Persistent QEMU trace cursors](DOS_QEMU_MIGRATION.md#read-a-persistent-qemu-fetch-trace) retain ordered dispatches and a replayable tail. V2 can supply translated bytes. Breakpoint bytes, completion and retirement remain unproven by a pre-dispatch stop. |
| `video.screenshot`, `video.probe` | Clock, media and input | [Retained source raster](QEMU_FRAME_CONTRACT.md#local-dos-client) with session, mode, frame, clock and revision identity. The stopped display capture is a separate operation. Sampling phase and application completion remain open. |
| `input.keyboard.press`, `input.keyboard.type`, `input.keyboard.state` | Clock, media and input | State reports owned queue/leases and immediate or scheduled receipts. Optional virtual keyboard extensions arm one timed chord or 1..64 US-layout characters, retaining a delivered prefix and held leases on cancellation. Native BIOS/IRQ witnesses separately inspect selected consumption cases |
| `input.keyboard.down`, `input.keyboard.up`, `input.keyboard.frame_edges` | Clock, media and input | [Stopped keyboard client](DOS_QEMU_CONTROL_CLIENT.md#paused-keyboard-edges) separates queued leases from hardware edges. Frame packets use the current owner, actual device capacity and keyboard journal. Wider consumption and replay behavior remain unqualified. |
| `input.mouse.move`, `input.mouse.click`, `input.mouse.button`, `input.mouse.state` | Clock, media and input | [Stopped CuteMouse client](DOS_QEMU_CONTROL_CLIENT.md#stopped-mouse-state-motion-and-buttons) with mode 13h driver readback, small calibrated motion and owned buttons. Coordinate clicks use explicit observed delivery. Other drivers, modes, timing and broad movement remain open. |
| `frame.step` | Clock, media and input | [Local source step](QEMU_FRAME_CONTRACT.md#local-dos-client) advances an active QEMU stream to one accepted raster or an earlier observed stop. Completed guest-frame equivalence remains open. |
| `state.save`, `state.load` | Checkpoints | [Local full process and workspace checkpoints](DOS_QEMU_CONTROL_CLIENT.md#full-project-checkpoints) use a project artifact and a fresh session on load. Raw, owned-machine and LE checkpoints have separate authority. DOSBox-X `.sav` files require the explicit fallback. |
| `layers.configure` | Layers and hooks | [Local source selection](CODE_LAYERS.md#select-a-qemu-dos-project-stack) checks session, generation, project definitions, original bytes and native readback. Task-private and direct backing controls remain separate. |

The raw transport remains an owned, bounded channel. Its failure policy—close
on uncertain dispatched I/O rather than replay—must survive the migration.
See [`dosbox_rpc.py`](../src/fdisbull/dosbox_rpc.py) and
[`qemu_machine.py`](../src/fdisbull/qemu_machine.py).

The process adapter preserves this policy across memory-search/report mixins
and persistence failures. A shared startup deadline covers staging and native
control; process identity is invalidated when a machine fails closed. Process
exit does not itself terminate the emulator. DOS's resident category is kept
separate from an inferred exit opcode, and retained source ranges come from
the observed allocation-chain intersection.

## Complete public debugger route ledger

The following groups enumerate the 85 routes found by resolving the
[`DebugWorkspace` router](../src/fdisbull/debugger.py) against `DebugSession`
and all its mixins. Engine-only and machine-only routes are not counted as
existing DOSBox capabilities. Backend selection, live ownership and
`debug-stop` also require explicit integration checks even though launch/stop
dispatch are outside this router dictionary.

| Group | Public routes | Inspected native availability; qualification remains open |
| --- | --- | --- |
| Core control and inspection | `debug-status`, `debug-tracking`, `debug-registers`, `debug-breakpoint`, `debug-delete-breakpoint`, `debug-memory`, `debug-run`, `debug-step`, `debug-contexts`, `debug-script` | Machine equivalents exist with different scope/signatures; the full legacy DOS script grammar and source mapping are pending |
| Explicit direct-write refusals | `debug-write-memory`, `debug-write-registers` | Legacy DOS deliberately refuses these routes; preserve that contract while native machine writes remain explicitly guarded |
| Memory investigations and driver context | `debug-memory-snapshot`, `debug-memory-apply`, `debug-memory-rule-tick`, `debug-desqview-observe`, `debug-bind-runtime-memory`, `debug-runtime-memory`, `debug-write-runtime-memory` | The three explicit ordinary RAM methods have a bounded review. Source and task authority, snapshots, rules and driver context require separate evidence. |
| Periodic memory rules | `debug-memory-rule-run` | Partial explicit QEMU virtual-clock route with guarded native RAM views, owned overlays and hook-aware stops; ten bounded authored native cases and a 1,159-test bounded regression passed; broader parity remains unqualified |
| Trace and predicates | `debug-trace`, `debug-trace-until` | Raw stopped-boundary traces; verified COM/MZ or explicitly bound embedded-LE source, register/PC/region predicates and saved event searches. Virtual profile adds stopped clock brackets and run/epoch-bound time ranges. LE code relation supplies no allocation/task authority; streaming and general action causality remain open |
| Waits and input | `debug-wait`, `debug-keyboard-press`, `debug-keyboard-type`, `debug-keyboard-state`, `debug-keyboard-down`, `debug-keyboard-up`, `debug-click`, `debug-click-frame` | Owned make/break/state routes and opt-in native timed chords/text have partial support; coordinate clicks have a guarded observed-INT33 profile. Legacy waits, other drivers/modes and guest layout remain open |
| Frames | `debug-screenshot`, `debug-frame-probe`, `debug-frame-advance`, `debug-frame-inputs` | Stored surfaces, renderer publication advancement, owned frame-key edges and retained-source RGB probes exist. Legacy raw RGBA and completed-guest-frame equivalence remain open |
| Checkpoints and Anchor Stones | `debug-save-state`, `debug-load-state`, `debug-save-anchor-stone`, `debug-load-anchor-stone` | Native serializers, admitted source/disk/control identity and fresh-process restore exist. Raw, COM/MZ, owned-machine and LE authority remain separate; broader device/workload qualification is open |
| Layers, code and controls | `debug-layer-stack`, `debug-layer-enable`, `debug-layer-patch`, `debug-code`, `debug-capture-code`, `debug-branch`, `debug-cave`, `debug-hook`, `debug-hooks`, `debug-delete-hook`, `debug-controls`, `debug-screenshot-hooks` | Bounded RAM/fetch/source layers, code views, hooks and experiment control receipts exist. Screenshot hooks admit a bounded stopped-surface preparation profile; fresh-frame and execution preparation, source/task/mapping and capture composition need qualification |
| Reproducible trials | `debug-save-experiment`, `debug-restore-experiment`, `debug-compare-experiment` | Bounded full-checkpoint baseline/candidate trials and final recovery exist. Incomplete/misaligned observations cannot prove equality; file/media/workload composition remains open |
| Checkpoint rewind | `debug-rewind-start`, `debug-rewind-status`, `debug-rewind-record`, `debug-rewind` | Native bounded checkpoint histories, branches and cold restore exist; separate stopped LE capture history does not broaden ordinary MZ authority |
| CPU/RAM deltas | `debug-delta-start`, `debug-delta-status`, `debug-delta-record`, `debug-delta-rewind`, `debug-delta-recover` | Native selected projections, guarded inverse, frozen partial-state boundary and full recovery exist. Hidden CPU/device rollback and continued execution from a partial inverse are not claimed |
| Frame history | `debug-timeline-start`, `debug-timeline-status`, `debug-timeline-advance`, `debug-timeline-rewind`, `debug-timeline-stop`, `debug-timeline-pin`, `debug-timeline-image` | Bounded checkpoint/PNG renderer DAGs, full or lossless delta retention, branches, pin reconstruction and fresh held-key ownership exist. Completed guest frames and broader file-aware composition remain open |
| Scenes | `debug-scene-check`, `debug-scene-assert`, `debug-scene-click`, `debug-scene-act`, `debug-scene-wait`, `debug-scene-navigation` | Reusable host algorithms, pending native frame/input dependencies |
| Macros, movement and proofs | `debug-macro`, `debug-move`, `debug-proof-check` | Bounded macro route is implemented with native ownership and one total deadline. Bounded model proofs and witnessed held-key movement are implemented; richer postconditions remain pending |
| Higher workflows and policy | `debug-workflow-observe`, `debug-workflow-act`, `debug-text-observe`, `debug-text-act`, `debug-assisted-travel`, `debug-spatial-policy`, `debug-spatial-action` | Pending coherent lower-level composition; preserve physical/assisted/story/fair-play distinctions |

The QEMU-only scheduling routes are `debug-input-schedule` and
`debug-input-schedule-observe`; cancellation/resolution uses
`debug-input-cancel-pending`. Their Python names are `input_schedule(delta_ns)`,
`input_schedule_observe()` and `input_cancel_pending()`. Saved scripts use
`input-schedule`, `input-schedule-observe` and `input-cancel-pending`, with the
same capability admission and one shared host deadline. They are additional
native surfaces, not new names in the 85-route legacy DOSBox qualification set.

`debug-mouse-button-click` is also QEMU-only. It routes directly to
`mouse_button_click`, with script operation `mouse.button-click`; it adds no
`GuestMouse` facade or legacy `DebugSession` stub. It does not replace the
coordinate/frame behavior of `debug-click` or `debug-click-frame`, and it adds
no row to the legacy RPC/public-route set. The complete current inventory has
145 required surfaces, including its explicit workspace additions.

### Surfaces a method count does not cover

- The Python-only `frame_rgba()`/`RGBAFrame` consumer needs decoded-pixel hash,
  size, stride, codec and frame-identity checks. Stored PNG export is a different
  path.
- COM/MZ source hashing, launch aliases, relocation validation, private target
  storage, explicit asset allowlists and disk mutation policy remain part of
  launch correctness. Keeping the original executable unchanged is mandatory.
- DOS process completion is observed **after cleanup of the selected PSP**.
  Child exit, returning TSR, reaching an exit interrupt, debugger shutdown and
  emulator death are separate events. Test remapped exit interrupts as a
  negative control.
- Protected/v86 execution needs observed mode and segment/page context.
  Selectors must not become DOS paragraphs by arithmetic. CR3 alone does not
  establish allocation or task lifetime.
- Native controlled dot-mode, the IDA endpoint, `serve`/`debug`, runtime doctor,
  capability discovery, packaged agent references and offline runtime setup
  are consumers of backend selection, not optional documentation polish.
- Static disassembly, binary diff, driver/module readers, code versions and
  persisted evidence remain host features. They do not need an emulator rewrite,
  but source identity, restart and artifact-isolation regressions still matter.
- BIOS, disks, graphics, sound, interrupts, EMS/XMS/A20/paging, QEMM and DESQview
  are compatibility obligations beyond the JSON protocol. A bare-metal fixture
  does not prove an actual DOS driver, scheduler or game works.
- [Cooperative block services](QEMU_DOS_BLOCK_SERVICES.md) cover region
  priority, masks, a single typed COM request, original or UIL selection,
  pending CP437 text preparation and selective joins. The guest retains
  effect ownership. Review completion, cancellation, duplicate notification
  and restored epochs independently. Wider effects and transparent region
  replacement remain open.

The tenth optional extension adds `vga_configuration` and the stopped
`vga_configuration_observe` / `debug-vga-configuration` / `vga-configuration`
routes. It requires the explicit virtual/precise profiles and the native
clock/display/retrace/configuration command set. A conservative raw vector and
write-time lifetime generation distinguish current configuration from the
configuration observed at a retained renderer publication. A-to-B-to-A,
same-size origin/pitch/panning and byte-order changes can invalidate identity
without changing dimensions. DAC palette and VRAM contents remain outside the
configuration vector. See the [configuration contract](DOS_QEMU_MIGRATION.md#observe-current-and-published-vga-configuration).

This separate QEMU observation adds no row to the frozen DOSBox promotion
inventory. A publication stamp does not prove raster coherence, guest frame
completion, BIOS mode identity, INT33 mapping or scene readiness. Native reset,
overflow and restore invalidation do not supply checkpoint parity. DOSBox
remains the default.

The eleventh optional [display-motion extension](../native/qemu-display-motion/README.md)
adds `mapped_mouse_motion`: `mouse_move_mapped`, JSON
`debug-mouse-move-mapped` and script `mouse.move-mapped`. Caller-declared rational
axis scales convert a bounded image displacement to exact QEMU REL event units.
The passive 2 ms attempt requires an empty owned queue and an explicitly stopped
nonempty publication whose current/published VGA generations agree. Native arm
and callback both check publication/configuration identity. A valid change
cancels before any motion event; the protected pending plan requires explicit
cancellation before a fresh request. Existing explicit run, clock advance and
clock auto-sync remain the execution routes.

This narrowly extends relative movement without supplying an absolute pointer
or verified driver calibration. Count values fit −127..127, with no rounding or
splitting; packet acceptance still remains unknown. An authored guest separates
packet receipt, application pointer commit and drawing, including a deliberately
wrong scale. Actual pixel travel, pointer position, raster freshness and arbitrary
INT33 behavior remain unqualified. This adds no promotion row.
See the [mapped motion contract](DOS_QEMU_MIGRATION.md#move-with-a-declared-image-to-relative-scale).

## Regression witnesses and promotion gates

These are existing candidate tests, not a report that this inventory ran them.
Use the narrow affected tests as each slice lands; run a wider composition only
to settle a remaining risk. Preserve local receipt identities and do not
automatically start hosted CI.

| Boundary | Existing witness files |
| --- | --- |
| Machine control, memory, capture, restart and source isolation | `tests/test_qemu_machine.py`, `tests/test_debugger.py`, `tests/test_debug_semantics.py` |
| DOS entry and process lifecycle | `tests/test_dos_com.py`, `tests/test_dos_launch.py`, `tests/test_dos_guest_exit.py` |
| Paired original game witnesses | `tests/test_qemu_dos_game_parity_native.py` (Tic-Tac-Toe full round/recovery/replay/reset/exit), `tests/test_qemu_dos_workloads_native.py` (source-assisted original Five Dice and Snake); these assetless fixtures do not qualify mouse, protected-game or full-raster behavior |
| Mode, mapping, QEMM/DESQview and searched RAM | `tests/test_dos_memory.py`, `tests/test_qemm_runtime.py`, `tests/test_desqview_runtime.py`, `tests/test_desqview_memory_native.py`, `tests/test_memory_search_runtime.py`, `tests/test_memory_rules.py` |
| Traces and event predicates | `tests/test_execution_trace.py`, `tests/test_execution_event_native.py`, `tests/test_protected_mode_trace.py` |
| Guest time, completed frames and input | `tests/test_debug_wait.py`, `tests/test_keyboard.py`, `tests/test_frame_capture_native.py`, `tests/test_frame_coherence.py`, `tests/test_screenshot_codecs.py`, `tests/test_protected_runtime_native.py` |
| Native one-shot virtual input, ownership and callback receipts | `tests/test_qemu_input_schedule.py`, `tests/test_qemu_input_schedule_native.py` |
| Sparse retained renderer pixels and exact publication identity | `tests/test_qemu_display_probe.py`, `tests/test_qemu_display_probe_public.py`, `tests/test_qemu_display_probe_native.py` |
| Current VGA configuration and configuration observed at publication | `tests/test_qemu_vga_configuration.py`, `tests/test_qemu_vga_configuration_public.py`, `tests/test_qemu_vga_configuration_native.py` |
| Declared image displacement and publication/configuration-bound relative callbacks | `tests/test_qemu_mapped_mouse.py`, `tests/test_qemu_mapped_mouse_public.py`, `tests/test_qemu_mapped_mouse_native.py` |
| Layers and code views | `tests/test_code_layers.py`, `tests/test_code_overlap_native.py`, `tests/test_runtime_code.py`, `tests/test_screenshot_hooks.py` |
| Checkpoints and histories | `tests/test_anchor_stone_cli.py`, `tests/test_rewind_native.py`, `tests/test_cpu_deltas_native.py`, `tests/test_delta_policies.py`, `tests/test_debug_timeline_deltas.py`, `tests/test_frame_timeline_native.py`, `tests/test_debug_experiments.py` |
| Scenes and workflow consumers | `tests/test_scene_domain_integration.py`, `tests/test_scene_readiness.py`, `tests/test_input_macros.py`, `tests/test_movement.py`, `tests/test_spatial_native.py`, `tests/test_progressive_scenes.py`, `tests/test_player_live.py` |
| Backend fallback, wrappers and Windows | `tests/test_dos_qemu.py`, `tests/test_ida_dosbox.py`, `tests/test_doctor.py`, `tests/test_dosbox_window.py`, `tests/test_windows_native.py`, `tests/test_win16_native.py` |

The scheduling host witnesses target hostile receipts, token/batch ownership,
terminal freeze, UTF-8 reason bounds, owned clock-budget cutoffs, early-stop
resolution and deadline/cleanup failures. Native witnesses use independent
IRQ1/IRQ12 state, an otherwise halted guest, retained renderer output, actual
DOS exit/TSR and retained JSON/scripts. They distinguish callback dispatch from
guest consumption and test source isolation and historical receipt reopening.
These file references do not assert a passing run; exact results and remaining
scope belong in the [handoff log](DOS_QEMU_HANDOFF.md).

Native tests have explicit environment inputs and may otherwise skip. For
example, existing raw-machine acceptance uses `FDISBULL_MACHINE_QEMU` with
`FDISBULL_REQUIRE_MACHINE=1`; DOSBox acceptance uses `FDISBULL_DOSBOX`; the
frame-timeline gate uses `FDISBULL_FRAME_DOSBOX` and
`FDISBULL_REQUIRE_FRAME_NATIVE=1`. The DOSBox-inside-QEMU gate additionally
requires its kernel and prepared initramfs. Record skips as missing evidence,
not successful native parity. Driver profile parsers and an absence-report
helper do not establish loaded QEMM or DESQview scheduling.

Before a future default switch, every required ledger row needs a declared
disposition and matching native evidence. Qualify a fresh launch, source
isolation, cold checkpoint restore, real DOS/driver/game cases and the actual
fallback-selection path. DOSBox and QEMU checkpoints remain backend-specific;
fallback means launching the same authorized target with the selected backend,
not replaying an uncertain mutation or loading an incompatible checkpoint.

## Preventing inventory drift

The coverage check derives public routes from the router and `DebugSession`
inheritance, including methods that explicitly refuse. Raw native names come
from the **complete reconstructed server**, not patch hunks:

```sh
python scripts/dosbox_rpc_census.py
```

The [160 KB pinned upstream member](../experimental/dosbox-x/census/README.md)
makes exact in-memory stable/layers reconstruction possible in ordinary offline
tests. Baseline/member, patch and resulting-source identities must all match.
The helper reconciles the complete known-method filter with every dispatch
use, rejects unknown syntax and requires explicit statement evidence for the
existing `input.mouse.state` prefix fallback. It accepts no new method merely
because its namespace resembles an old one.

The host literal scan covers session/mixin helpers and
`runtime_source_matching`, expands literal `_keyboard_call` operations and
accepts all syntactically valid RPC namespaces. In particular,
`runtime_source_matching._descriptors` calls `debugger.execute_command` with
`CPU` on DOSBox-X. Its QEMU path reads the same table directly from a
stopped observation. The paired diagnostic client checks both paths against
the authored descriptor layout. This covers a single protected-mode fixture.

There are 36 stable / 37 layer-profile RPC names and 85 legacy public routes.
The earlier 35-row RPC ledger missed unchanged upstream `debug.output.read`
and `debugger.execute_command` because neither name occurs in a supplied patch
hunk. Both now have explicit local compatibility dispositions. With `debug-tracking` and `debug-step`, the current gate covers **145 surfaces plus seven campaigns**. The diagnostics are read-only and
restricted; no arbitrary monitor-command passthrough is added.

Tests require exact ledger equality, unique entries, complete work-plan
partitioning, recognized slices and existing witnesses. They also reject
missing/extra declarations or dispatch, missing fallback code and source/hash
drift. A native patch/manifest update is checked automatically against the
same pinned baseline, without rewriting a generated census list. New or
removed surfaces require deliberate inventory changes. Referenced tests,
advertised capabilities and importable methods never qualify native parity.

### 2026-11-16: scoped digital SB16 audio

The optional [SB16 extension](../native/qemu-sb16-checkpoint/README.md) adds
U8 mono/stereo guest voices with retained 32 kHz mono U8 PCM and passive
DSP/DMA/IRQ/timer/mixer checkpoint restoration. The
[dated receipt](evidence/qemu-sb16-checkpoint-2026-11-16/README.md) gives the
authored, application and preservation gates separately. This is an explicit
profile and exact native-build contract. OPL/FM/music, ideal amplitude and
paired DOSBox-X audio remain unqualified. The backend default and retirement
gates do not change.

### 2026-11-16: corrected bounded history-root CPU continuation

The [timing fix](evidence/qemu-history-cpu-timing-2026-11-16/README.md) pins the
virtual profile's RTC to VM time and moves selected SB16 DMA service off the
host idle loop. The actual Doom explicit/root continuations now match full
exposed CPU as well as PCM/chunks, device, image and clock/count across hot and
separate-process recovery. This resolves the observed endpoint discrepancy
for the qualified tuple. It does not enable general deterministic replay,
complete a whole migration milestone or change the default/removal gates.

## 2026-11-16 OPL2 qualification update

The distinct `sb16-opl` profile provides bounded combined FM music and digital
effects persistence on its exact native/tool tuple. It retains OPL operator,
envelope/LFO/noise/register and wrapper state plus two named audio voices and
callback order. Original Doom passes six hot/cold selections and all four full
CPU/media continuations through explicit and history-root checkpoints.
[Detailed gates](evidence/qemu-opl-checkpoint-2026-11-16/README.md) keep signal,
persistence, native preservation and broader compatibility evidence separate.

FM/OPL2 is no longer wholly untested, but this does not close general device
parity: OPL3, MIDI, hardware-timed AdLib timers, analog waveform fidelity, paired
DOSBox-X comparison, broad mixed-device stress and portable delivery remain
unqualified. Existing trials, histories, layers, hooks and IRQ contracts retain
their prior scope. DOSBox-X remains the default and is retained. No CI.
