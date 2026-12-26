# Choose an investigation workflow

Use this reference to route a task to the smallest relevant fDisBull surface.
Every command uses caller-selected paths. The Python package does not include an
emulator, target executable, game files, saved states or project databases.

## Contents

- [Start from the user's outcome](#start-from-the-users-outcome)
- [Static analysis, media and source catalogs](#static-analysis-media-and-source-catalogs)
- [Native investigation, rewind and macOS capture](#native-investigation-rewind-and-macos-capture)
- [Scenes, maps and movement](#scenes-maps-and-movement)
- [Seed scene hypotheses from guides](#seed-scene-hypotheses-from-guides)
- [Player, Z scenes and direct guest interpreters](#player-z-scenes-and-direct-guest-interpreters)
- [Common UIL, multi-target UDC and console synthesis](#common-uil-multi-target-udc-and-console-synthesis)
- [Research-backed progression](#research-backed-progression)
- [Retain knowledge without overstating it](#retain-knowledge-without-overstating-it)
- [Retrieve bounded output](#retrieve-bounded-output)
- [Compare related programs](#compare-related-programs)

## Start from the user's outcome

Use this table as a menu. Known operations need no repeated discovery pass.
For repeated game work, grow the cumulative Z harness in
the runtime-navigation reference below; batch questions sharing a screen.

| Need | Starting point | Evidence boundary |
| --- | --- | --- |
| Unsure which concrete probe to run or how to interpret its result | [next steps](next-steps.md) | Two executable recipes and bounded recovery branches; adapt arguments from observed state. |
| Interpret a structure or locate candidate accesses | [types and addresses](analysis-types.md) | Authored layouts and static candidates, not observed runtime semantics. |
| Resolve an unknown capability, changed setup or actual provider failure | `capabilities`, `methods`, `doctor` | Discover only the missing information; `doctor` runs separate runtime acceptance. Known operations can proceed directly. |
| Unpack GOG installers, extract MZ/AGI members or audit AVI video | `media-modules`, `media-inspect`, `media-extract`, `gog-list`/`gog-unpack`, `capture-audit` | Non-executing structural extraction or full-frame RGBA hashing only; no guest clock mapping or execution proof. See [media-modules.md](media-modules.md). |
| Identify or analyze an x86, ARM64 or Cortex-M binary | `identify`, `inspect`, `import`, `analyze`, `auto-analyze`, `analysis-status`, `functions`, `disasm`, `xrefs`, `render` | Static decoder facts and stored SQLite analysis only; candidate functions, indirect transfers and budget frontiers stay labeled. |
| Find a candidate field/value/writer; resolve an exhaustive or disputed claim when required | Names, bounded record reads, xrefs or a short watch | Retain the first useful positive witness. Use [binary-claim-verification.md](binary-claim-verification.md) for exhaustive controls, absence and cross-edition claims. |
| Inspect console cartridges, CUE/ISO discs or Saturn SH-2 / SNES 65816 | `rom-inspect`, `disc-inspect`, `rom-disasm`, `fdisbull.snes_decode` | Header/track facts and mode-explicit instruction decoding; decoding never proves a region is reachable code. |
| Index edition-pinned source or verify period build-to-byte maps | `source-create`, `source-import`, `source-search`, `source-concept`, `source-build`, `source-map-native` | Separate from `.fdb` projects; lexical/vector ranks and symbol names require independent native qualification. See [source-and-concepts.md](source-and-concepts.md). |
| Observe actual DOS, Windows PE64 or macOS ARM64 behavior | `debug PROJECT ...`, `Project.debugger()`, `macos-observe`, `macos-snapshot`/`macos-session` | Requires a compatible external backend and authorized target; verify live source/version binding and real guest or UI effects. |
| Reuse visible controls, audit coordinate domains or map a route | Versioned scenes, `debug-scene-domain-audit`, spatial maps, `debug-spatial-domain-audit`, `session.move()` | Authored geometry or observed segments; unknown cells, scrolling overhangs and engine movement remain separate. |
| Run an authored slice, `text-host` projection or shared-IL Z service | `fdisbull-player` (`--package`, `--connect`, `--backend-command`), `fdisbull text-host` | Projections are bounded interfaces, not full game parsers; action freshness, batch journals and checkpoints have distinct contracts. |
| Inspect or lift Sierra AGI v2 or Z-machine v3 guest scripts directly | `decoder-modules`, `module-analyze`, `module-lift`, `agi-logic`, `agi-scenes`, `kq1-bow-*`, `story-info`, `zmachine-*`, `zork-uil`/`zork-intents`/`zork-scenes` | Guest-language front ends work without an x86 `.fdb`; unmodeled engine effects and residual IR remain explicit. |
| Compose typed indexed UIL into Python/JS, native links or desktop windows | `uil-check`, `uil-catalog`, `uil-run`, `uil-link`, `uil-components`, `uil-compile`, `uil-build`/`uil-seal`, `uil-desktop*`, `uil-fold`/`uil-expand`, `uil-store` | Emits standalone code or fixed-arena AppKit/X11/Win32 shells; build/seal is not runtime or source-equivalence qualification. See [common-uil.md](common-uil.md). |
| Reconstruct DOS blocks, retarget memory UIL or synthesize console ROMs | `udl-*`, `udc-*`, `code-backings`, `build-memory-*-shell`, `console-udc`, `rom-game-lift`, `genesis-replay-*`, `nes-multicart-*`, `shadowrun-*` | Scoped to declared spans, arenas or reviewed ROM profiles; qualify `original → UIL` and `UIL → target` edges separately. See [udl-uil-udc.md](udl-uil-udc.md). |

For concise command routes in a source checkout, read `docs/AGENT_QUICKSTART.md`.
Use `fdisbull methods` and `<subcommand> --help` rather than guessing flags.

## Static analysis, media and source catalogs

Inspect before importing so format, slice and image profile are explicit:

- **DOS & 16/32-bit x86:** pass `--image com` for DOS COM files (a `.com` suffix
  alone is not format evidence), `--image ne` (or auto-detection) for 16-bit
  Win16 NE logical `ne:seg:offset` segments, and `--image ail` for Miles AIL 2
  `.ADV` audio drivers (`dos-services` names DIGPAK/MIDPAK `INT 66h` calls;
  `omf-catalog` builds OMF library signature catalogs). Bounded mixed 16/32-bit DOS/4GW
  LE objects and internal fixups load into the existing x86 analyzer.
- **Desktop & embedded:** import PE32/PE64 (plus optional `managed` .NET CIL),
  Linux ELF, Mach-O ARM64 (`--slice-arch arm64`, with `code-backings` and
  optional source-bound `ghidra-arm64` instruction/C diagnostics), or static
  Armv7-M Cortex-M flash profiles (Thumb/Thumb-2 vector-table traversal).
- **Console & recorded media:** inspect cartridge headers (`rom-inspect`),
  CUE/BIN + ISO 9660 tracks (`disc-inspect`), bounded Saturn SH-2 ranges
  (`rom-disasm` across Capstone, Ghidra and `saturn-recomp`), and mode-explicit
  SNES 65C816 spans (`fdisbull.snes_decode`). For finalized AVI recordings,
  inspect a useful frame for a visual lead. Use `capture-audit` for a requested
  recording-integrity, completeness or timing claim, not before every pixel read.

Start recursive analysis with an explicit instruction budget and check
`analysis-status` or `advanced-status` for pending work; a bounded stop never
establishes convergence. `render` and `render-cfg` export PNGs from stored
project state without launching a GUI or target. For container extraction,
collection intake, edition diffs and consumer-safe media reduction, read
[formats-and-media.md](formats-and-media.md). When screening for an embedded
bytecode VM or cross-file loader edge, read [methodology.md](methodology.md).

## Native investigation, rewind and macOS capture

Launch only with the user's actual executable, game directory, byte version and
compatible backend. DOS (`dosbox`, `rust-dos` or QEMU), PE64 (`wine`/QEMU) and macOS probes
have distinct capabilities; live JSON debugging requires a retained session
(`serve` or `debug`), never a one-shot `request`. Prefer ordinary guest input
with explicit guest-time and wall-time ceilings, and verify input consumption
before interpreting display or memory changes. Checkpoint restore never rolls
back mounted host files or external services.

- **Experimental Rust-DOS for original COM and MZ images.** Supply the
  installed executable to `doctor --backend rust-dos --executable PATH` for a
  disposable native check. Launch a private copy with `debug PROJECT --backend
  rust-dos --executable PATH --game-dir DIRECTORY`. Keep the database outside
  the mount. `--dot-mode` mirrors paused frames through an optional local Tk
  viewer. `--deterministic` enables guest millisecond stops and draw history.
  When using a compatible fork, pass `--native-extensions` to both doctor
  and debug, or `native_extensions=true` on JSON launch. Check
  `capabilities.native_features` before selecting a control. With
  `run_data_range_v1`, a default read or write breakpoint watches
  actual interpreter transfers, including unchanged stores. Check
  `instruction_breakpoints.native_range.max_ranges` before adding a
  second range. Inspect all matched IDs after a coalesced stop.
  Check `native_data_watch` for the hit, observed instruction count
  and any interruption. The ordinary watchpoint still samples changes.
  Inspect `native_fetch` for each execute substitution, `native_restart`
  for each REP group and `sampling` for each draw. With `next_retrace_v1`,
  use retrace sampling to observe a VGA latch with unchanged pixels.
  With `next_render_v1`, request `sampling="render"` to capture the
  completed debugger composition at that pause. Check the first image
  against `completed_render.sha256`. A checkpoint after input drains
  can have a different image. Host presentation is unobserved.
  Keyboard controller delivery alone does not prove a guest read.
  A key release can still be queued after the input operation completes.
  Check `keyboard_delivery_readback` on restore when present. For a
  portable text action, observe the context again after saving or loading
  a checkpoint and take the target and token from that observation.
  Native pacing reports
  `acceleration.method=native_fast_resume` and owner batch counts.
  On stock builds, for an eligible 500–600,000 guest ms
  run, `fast_forward: true` can transfer the interval to a temporary worker.
  The mount stays writable. Read `acceleration.worker_stop` for the worker
  stop and `outcome` for the run. The original process reports a load.
  Check `fast_forward_effective` for observed guest batching and
  `acceleration.reason` for ordinary execution. Timing gains vary.
  For deterministic text and custom keyboard durations, inspect the
  requested and nominal guest ticks in `pacing`, then confirm the op via
  `debug-input-result`. A zero queue can precede the delivery receipt.
  Default deterministic text uses 40 ms holds and gaps. For a portable
  script, finish a batch before sending another. Ctrl+F12 and Ctrl+Shift+S
  without Alt are reserved by the emulator.
  For a known 80×25 display, `debug-click-frame` accepts
  `cell_grid: [80,25]` with zero-based `x` and `y` cell indexes. Check
  the returned pixel target and the guest effect. The default position
  is the cell center. To match DOSBox-X mouse coordinates on Rust-DOS,
  use `placement: "dosbox"` on `debug-click-frame`, a saved `click-frame`
  step or Z's `session-click`. Use only 80×25 text, 320×200 mode 13h
  or 640×480 mode 12h with the default driver ranges. Compare the
  guest's readings after a run. The physical screenshot pixels can differ.
  Use the same grid on `debug-frame-probe` to sample cell centers. For a
  320×200 DOS game doubled by one backend, compare `samples[i].cell` and
  `rgb6` across runs. Keep the native `x`, `y` and `rgb` for exact evidence.
  The six high bits discard color information. A visible mouse cursor can
  cover a cell, so verify game state independently.
  With a known linear mode 13h layout, add `mode13h: true` and
  `cell_grid: [320,200]` to read the paused guest's `vram_byte` at each
  `vram_offset`. A completed display frame can lag these bytes. Compare the
  two observations separately. Only use `dac_rgb` if the server supplies it.
  In draw history compare `first_observed` to the final pause after input
  drains. A single draw count can span two different RGB images.
  A saved screenshot can request `png-indexed` for at most 256 colors.
  Rust-DOS serves RGB24 even when a shared script requests `rgba-zstd`.
  The latter archives an opaque RGBA PNG. Keep original screenshots.
  Grid overlays are separate RGB images.
  Add `--real-mode` to disable EMS and verify real-mode entry. Match both
  launch options when restoring a checkpoint. Real-mode traces collect a
  separate CPU sample per fetch, so start with a short count.
- **Protected-mode stops in Rust-DOS.** Check `debug-registers` for
  `cpu_mode`, full `instruction_pointer` and `address_context`. CS is a
  selector. Use short native traces to inspect `protected-unmapped`
  fetches by selector and EIP, mnemonic or registers. The verified
  stops have no DOS project address. On restore, check the value of
  `protected_cpu_readback` before attributing a prior CPU state.
  Use a witnessed physical binding when paging is on. A linear binding
  requires paging off. For a paged `debug-memory-snapshot`, specify a
  `task_id` and inspect `capture.pages`. Only ordinary 386 4 KiB pages
  with verified physical bytes qualify. Guest RAM spans 0x500–0x9FFFF
  and installed memory from 1 MiB to below 16 MiB with A20 enabled.
  Rebind after a restore. For timed rules, a hook interrupts the run
  before the next tick.
- **DOS/4GW programs in Rust-DOS.** Launch the `--image le` project
  directly, then send `debug-le-entry` at the first stop, with no pending
  input, debugger points or active history. It verifies the entry object and
  stops at the LE entry. Check `unplaced_objects` before choosing a data
  address. The mapped objects take flat project addresses in
  breakpoints, watches, memory reads and guarded edits. Objects can move by
  different amounts, so never reuse the code displacement for data. After
  every state restore, run `debug-le-map` again. For Z native calls use
  the observed runtime addresses. Pass the DOS command
  tail with `--arguments` and a program subfolder with `--guest-dir`.
- **Portable DOS steps.** Use `debug-step` or the script operation `step`.
  The default is `mode: "into"`. Use one `mode: "over"` at a direct near
  call in verified 16-bit DOS code. The shared interrupt cases are
  `INT 10h` to set mode 13h or query the video mode, and `INT 33h` to
  query mouse state. Check `completed`, `steps` and
  `outcome` before proceeding. A matching return PC and stack establish
  the boundary only. A callee breakpoint can interrupt the operation.
  Even a completed count can coincide with an operator stop. Inspect it
  before resuming, or give the step an explicit `expect` in a saved route.
  When `coincident_operator_stop` is true, a hook and an independent
  control both fired. Inspect the pause and use a new request to resume.
- **Portable DOS traces.** To leave the last instruction pending on
  DOSBox-X and Rust-DOS, set `view: "before-last"` on `debug-trace`.
  Check `metadata.trace_window.complete` and `pending_project_address`.
  A count of one leaves the current PC in place. Rust-DOS stores the
  pending observation separately. Only the preceding native fetches
  enter event search. For shared scripts compare `registers.project_address`,
  `registers.general.eax` and `memory.hex` at the chosen stop.
  For target termination, use a run with `expect: "guest_exit"` or
  `"guest_tsr"` and check `stop.exit_code`. A Rust-DOS child returning to
  its parent has a separate `program_exit` stop.
- **Rust-DOS control limits.** Native watches stop on changed values.
  Use bounded runs or steps for ranges of up to 256 bytes. On a combined
  watch, inspect `stop_reason.range_change` and remove the logical ID. To
  include unchanged writes or reads, start near the target instruction and
  use `debug-breakpoint` with `view: "instruction"` and `access: "w"`, `"r"`
  or `"rw"`. Add `"x"` in the same view for an analyzed PC. Remove native
  controls and layers first. For active layers use `view: "layered"` on
  every checked point. Default budgets are 128 instructions per request
  and 256 bytes per string operand. The first `instruction` point can
  set `max_steps` up to 10,000 and `max_string_bytes` up to 65,535.
  Local loops can use checked register batches. Inspect `batched_steps`.
  Supported cases include local and 16:16 far transfers, bit operations,
  ENTER, LEAVE, word and dword stack operations, arithmetic and strings.
  Scalar, shift and bit operands can use 32-bit addresses within a
  verified 64 KiB segment. Checked FS and GS accesses include scalar
  operands and MOVS, LODS and CMPS sources. Check the reported indices
  before attributing an access to a repeated operation.
  The instruction view stops after the native instruction. For partial REP
  stops use `view: "dosbox-rep"` for the usual four-element groups or
  `"rep-element"` to expose each visit. For explicit remaining counts use
  `view: "rep-boundary"` and `rep_boundaries` pairs of analyzed instruction
  `address` and `remaining_cx`. Mark those comparisons as assisted.
  All three modes change CX and IP while
  paused. Check `rep_restarts` for those edits. DOSBox-X CPU slices can
  end a group early. Use `stop_reason.data_accesses` for both sides of a copy
  and `matched_operand_indices` for the ranges that fired. A paused execute
  substitution can read and write checked data in the mapped image. It
  uses zero guest cycles and reports `native_fetch: false`. Compare
  `guest_ram_bytes_written` with the data readback. Use a RAM layer for a
  guest-visible patch. For `debug-trace` with `view: "layered"` give an
  explicit count up to 128. Only the separate `metadata.native_traces`
  artifacts qualify for native event search. Check `stop.source` and
  `stop.registers_stage` on runs and steps before attributing an effect.
  A full restore clears controls. Restoring an experiment
  also rebuilds its captured controls and hook counts. For checked points,
  use fresh bindings from `$controls.breakpoints.OLD_ID.breakpoint_id` and
  compare with an empty layer stack. For older Rust-DOS saves with active
  layers, pass independently recorded `expected_layers` to `debug-load-state`.
- **Anchor Stones:** full native saved states use `debug-save-anchor-stone`,
  `debug-load-anchor-stone` and offline `debug-anchor-stone-info` (legacy state
  method names remain compatible; see `docs/ANCHOR_STONES.md`).
- **Automatic DOS frame/input timeline (`frame_timeline` backends):**
  `debug-timeline-start`, `debug-timeline-advance`, `debug-timeline-rewind` and
  `debug-timeline-pin` maintain a live cache of completed frames and full states
  with physical keyboard make/break edges scheduled before selected frames.
  `storage_mode='delta'` optionally retains lossless native-payload deltas with
  bounded keyframes; full native capture still happens each frame
  (`docs/FRAME_INPUT_TIMELINE.md`, `docs/FRAME_STATE_DELTAS.md`). Unrecorded
  input or execution invalidates the cursor; frame cadence depends on the guest
  video mode rather than an assumed 60 Hz. Rust-DOS instead records observed
  draw increments (`exact_renderer_boundary: false`) at later CPU stops.
  Inspect `draw_observation` for the time interval. To narrow this interval,
  pass `sampling: "step"` and optionally `max_steps` (1–4096 per draw,
  default 256) to either advance method. Compare `previous_stop` and
  `first_stop`. A native step can be part of a REP instruction.
  Use `debug-timeline-image` with `observation: "first_observed"` if
  `first_image_retained` is true. Only the checkpoint restores state.
  Schedule at most one
  paired key tap per draw. A pending receipt can complete on a later draw.
  Check `delivered_ns` before attributing effects and restore complete states.
- **Bounded next-fetch DOS rewind:** `debug-rewind-start`, `debug-rewind-record`,
  `debug-rewind-status` and `debug-rewind` step across recorded next-fetch
  states without instruction-retirement claims (`docs/DEBUGGER_REWIND.md`).
- **CPU and RAM delta rewind (DOSBox, Rust-DOS and Wine/QEMU x86-64):** `debug-delta-*`
  records net exposed-register and declared writable RAM changes anchored to one
  full recovery stone (`docs/CPU_RAM_DELTAS.md`, `docs/WINE_CPU_RAM_DELTAS.md`).
  Default undo blocks execution, capture and snapshots until full native
  recovery. Passing an explicit `policy` (`name`, `preserve_registers`,
  `preserve_memory`, and `allow_partial_resume: true`, e.g., for caller-evidenced
  RNG bytes) ends the chain and permits experimental continuation with
  `partial_restored: true` and `resume_safe: false`—never report such a run as
  deterministic TAS replay or machine parity.
- **DOSBox watchpoints and guest exit:** normalized DOSBox data watches report
  `instruction_completed=null` and `registers_stage="after-access"` (check
  remaining `CX` on `REP` operations before claiming completion). Backends
  advertising `lifecycle.dos_guest_exit` distinguish selected-PSP `guest_exit`
  cleanup from resident `guest_tsr` or session shutdown.
- **macOS ARM64 & reversible UI capture:** `macos-observe` runs a source-bound
  ARM64 executable to a single LLDB breakpoint. On macOS 14+, `macos-snapshot`
  inspects displays and target accessibility without input; `macos-session`
  journals bounded captures (and, only with `--live`, declared status-menu or
  `CFPreferences` trials) using CoreGraphics global logical coordinates, while
  `macos-session-recover` restores owned pending changes (`docs/MACOS_REVERSIBLE_CAPTURE.md`).

## Scenes, maps and movement

Use scenes for versioned screen context, pixel masks, `visible`/`ready`/`enabled`
predicates and guarded actions, and spatial maps for game-unit safe regions,
actor footprints, obstacles, hazards and interaction zones. Resolve relevant
off-screen or scrolling-coordinate uncertainty with `debug-scene-domain-audit` or
`debug-spatial-domain-audit`. Read [scenes.md](scenes.md) for scene authoring
and [runtime-navigation.md](runtime-navigation.md) for spatial policies
(`physical`, `assisted`, `story`, and voluntary `--fair-play`), bounded route
proposals and sparse pixel/memory probes.

## Seed scene hypotheses from guides

Start with the current scene and a small likely frontier. External guide labels,
exits and prerequisites remain hypotheses until bound to the selected source and
observed at runtime where required. Visual claims need viewed frames rather than
text transcripts alone; keep future guide spoilers out of live player narration.

## Player, Z scenes and direct guest interpreters

- **Standalone `fdisbull-player` & `text-host`:** `--package` evaluates an
  authored JSON slice; `--connect HOST:PORT` attaches to `fdisbull text-host`
  over trusted local loopback; `--backend-command` runs a local Z scene service
  (such as `python -m fdisbull.il_scenes`, `fdisbull.strategy_z` or
  `fdisbull shadowrun-z`) without a shell and with `--backend-timeout`. `--live`
  checkpoints turns; `--batch-plan` and `--batch-journal` record ordered
  dispatches and pause partial or notice-interrupted steps for certified
  checkpoint reconciliation (`docs/Z_BATCH_RECOVERY.md`, `docs/Z_REPLY_RECOVERY.md`).
- **Original-backed DinoPark Z (`fdisbull.dinopark_z`):** verifies and launches
  the user's original game via DOS UDC in a new private work directory. Supports
  loans, land, fencing, supplies, Coelophysis/catalogue purchases, hiring, park
  opening, month rollover, `save park` disk persistence and named menu/quit
  actions (`docs/DINOPARK_Z.md`). When an error leaves a stopped reachable guest
  in `recovery_required`, new actions and checkpoints refuse until an explicit,
  previously qualified checkpoint restore re-verifies native fields and scene
  identity.
- **Direct AGI v2 & Z-machine v3 front ends:** `decoder-modules` and
  `module-analyze` inspect AGI v2 logic or checksum-qualified Z-machine v3
  stories (`story-info`, `zmachine-disasm`, `zmachine-analyze`) without a native
  `.fdb`. For AGI 2.917, run `agi-scenes --stage outline|resolve` (see
  [agi-scenes.md](agi-scenes.md)), lift bounded components with `module-lift`
  (including `--control-flow compact` and `--effect-profile agi-2.917`), compare
  leaf invocations against live DOS via `AGIDOSHostAdapter`, or evaluate the
  qualified KQ1 bow (`kq1-bow-intents` / `kq1-bow-evaluate`). For Zork I R88,
  `zork-uil` lowers word16 IR, `zork-intents` adds source-linked mailbox rules
  with fault receipts, and `zork-scenes` recovers 110 named rooms and 352 exits
  with live guards and explicit residual IR (see [scene-recovery.md](scene-recovery.md)).

## Common UIL, multi-target UDC and console synthesis

- **Indexed Common UIL (`uil-*`):** validate (`uil-check`), build UDL semantic
  catalogs (`uil-catalog`), evaluate copy-in/copy-out frames (`uil-run`), fold
  or expand hierarchies (`uil-fold`/`uil-expand`), persist immutable packages
  (`uil-store`/`uil-info`/`uil-list`), emit standalone Python/JavaScript or link
  and compile native `macos-arm64`, `linux-x64` and `windows-x64` realizations
  with C/ASM component selection (`uil-link`, `uil-components`, `uil-compile`,
  `uil-build`, `uil-seal`), and build fixed-arena AppKit/X11/Win32 desktop
  shells (`uil-desktop`, `uil-desktop-build`, `uil-desktop-seal`). Follow
  `common-uil.md` for schemas and qualification gates.
- **DOS, Web and Multi-Target Memory UDC:** capture byte-exact MZ/COM definitions
  (`udc-*`, `udc-native-*`), overlapping x86 `code-backings` / `code-layout`,
  and selectable block/memory layers (`store-*-contract`, `store-*-udl-layer`,
  `select-*-udl-layers`), retargeting pure or bounded-memory word arenas across
  Wasm/WebGPU (`build-web-*`, `build-memory-web-*`), macOS ARM64 AppKit
  (`build-memory-macos-shell`), 32/64-bit Windows GDI and Linux X11
  (`build-memory-desktop-shell`), and segmented 16-bit Win16 NE
  (`build-memory-win16-shell`).
- **Console synthesis (`console-udc`, Genesis, NES, SNES):** compile shared
  8/16-bit UIL to native NES or Sega Genesis ROMs (`console-udc`), package
  authored-compatible NROM pairs (`nes-multicart-*`), export repeatable
  *Miniplanets* procedural game/audio/display/PSG bundles to banked NES or
  native Genesis (`rom-game-lift`, `genesis-replay-*`), or build bounded
  prepared-state *Shadowrun* Genesis and SNES slices (`shadowrun-*`, with native
  `macos-arm64` recommended for desktop play and NES slices scoped as bounded
  research). Follow `udl-uil-udc.md` for every target's exact contract.

## Research-backed progression

For normal progression or source-assisted recovery, read
[recovery-research.md](recovery-research.md) to pin editions, build
source-attributed milestone checklists and test candidate transitions. Use
[semantic-contracts.md](semantic-contracts.md) to compare guards, effects,
timing and projection losses across representations while keeping unrecovered
behavior in working lower-level IR.

## Retain knowledge without overstating it

Retain useful candidate names and associations immediately with a short hypothesis
marker and observation reference. Promote supported facts into versioned scenes,
anchors, catalogs or UIL when it lowers later cost. After a source, resource,
room, layer or backend change, revisit only affected dependencies. Keep target-specific addresses and private
paths in project evidence rather than in reusable skills.

## Retrieve bounded output

Core JSON replies default to 64 KiB inline. Oversized results return an
`fdisbull-output-ref-1` marker (`complete: false`, `status: artifact_required`)
while retaining the execution summary separately. Inspect or slice the archived
JSON with `output-info`, `output-select ARTIFACT POINTER --max-bytes N` (use
`/state` for raw `il-run` and `/result/state` for wrapped `request`),
`output-read ARTIFACT --offset N --length N`, or `output-export ARTIFACT
NEW_PRIVATE_PATH` outside Git. Retrieval never reruns the target.
`output_unavailable` means serialization or storage failed and no artifact
exists; it never implies rollback or permission to replay a side effect. Output
artifact IDs are distinct from `.fdb` debugger artifact IDs and live in
user-data `fdisbull/output-artifacts` (or `FDISBULL_OUTPUT_ARTIFACT_DIR`).

## Compare related programs

Use `export-types` / `import-types` and `export-signatures` / `import-signatures`
to transfer unbound structural layouts and closed function signatures after
verifying each target's own alignment, pointer width, endianness and ABI. Keep
byte signatures distinct from semantic correspondence (`link-snippets`), refuse
fixed segment transfers across models, and record accepted, rejected and
still-candidate links explicitly.
