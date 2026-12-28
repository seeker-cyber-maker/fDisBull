# fDisBull agent quickstart

Use this page to find the right fDisBull interface for a task. Replace every
example path with a path selected by the user. The Python distribution does not
include a native emulator, game files, saved states or project databases.

Reuse an established executable, project and live session. Select the operation
that advances the current question; use discovery or diagnostics when an
interface is unfamiliar, the environment changed, or a capability failed.
Keep useful guesses labeled and move on once the next step has enough evidence.
Existing tool results and artifact IDs supply routine provenance; do not repeat
hashing, logging or successful probes merely to restate them.

Choose the deliverable before the backend: a finding, a reusable harness over
the original program, a semantic UIL representation, or a replacement on a named
platform. State the success condition and the smallest next action; use the
user's existing answers and clarify only consequential missing choices. A request
to automate Notepad can finish with open/edit/save actions. Available porting
capabilities do not make a port part of that request. For depth selection,
control tracing and string-hit classification, retrieve
`agent-skill --reference references/task-framing.md`.

For human-facing results, choose `overview`, `practical` or `technical` detail
for the intended reader. Default a human observer to an overview: purpose,
supported finding, actual observations when available, implication, uncertainty
and next step. Explain screenshots in
that story and retain technical evidence by reference. Human corrections or
domain knowledge can refine labels, hypotheses and priorities in the existing
dossier/queue; ask at useful decision points and keep independent work moving.

For repeated game work, grow a Z harness as you investigate, starting with menu
choices and global controls such as map centering and zoom. Expose each learned
action immediately and compose routes from those handlers. Add automated
navigation, same-screen placement, scene-start presets and programmatic engine
actions as they become available. Use the cheapest compatible capability on later
visits. Group compatible tests by scene, share observations, and use distinctive
in-range values to test several HUD candidates together; split only ambiguous
results. A Z/UIL harness can keep using the original engine and needs no UDC port.
Use the retained controller's `capture-action` to save a learned control immediately;
`execute:true` couples its first attempt to before/after frames. Named replay has
no extra observation cost. `frame` with `grid:20` helps identify small toolbar
controls. Use `serializer-discovery` to find loaded-code candidates before the
existing serializer extractor. Keep `record-frontier` file work running beside
navigation: new handoff files can unlock record recovery while Save is unresolved.
The [runtime navigation reference](../src/fdisbull/skills/fdisbull-investigate/references/runtime-navigation.md)
describes these operations and the native save/load discovery chain.
Use `capture-native-call` to observe a recovered original call and retain its
inputs, return and short continuation. `invoke-captured-call` reuses the captured
CPU/stack context in that live owner for UI-free repetition. `work-queue` and
`run-work` keep a few actual dependencies executable; successful captures publish
entry, return and continuation facts separately. Full evidence stays by reference.

Freeware/homegrown targets and variants may be repository fixtures or PR/MR
attachments with their included notices and original identities preserved. Other
game binaries/assets, story files, saves, emulator states and raw game-containing
databases/archives remain private. Target fixtures stay out of tool packages.
New FDBs store external payload references with exact size/SHA-256 and loader provenance;
the private object store is never a publication artifact. See
[external targets](EXTERNAL_TARGETS.md) for explicit divergent-source approval,
separate analysis, legacy migration and remaining export limits. Semantic
UIL/game representations are permitted pending sanitation, without embedded
original files. Hash equality is byte identity, not publisher authenticity.

When operating in containerized or agent environments where the working directory
or `$HOME` resides inside a Git checkout (e.g. `/workspace/.git`), fDisBull's
private storage guards deliberately reject creating object stores or databases
there to prevent accidental repository pollution or leakage of binary assets.
Configure private external stores outside Git ancestry before running an import
or analysis:
```sh
export FDISBULL_TARGET_STORE=/tmp/fdisbull-targets
export FDISBULL_OUTPUT_ARTIFACT_DIR=/tmp/fdisbull-artifacts
```
Place all `.fdb` analysis databases in `/tmp/` or another private directory
outside Git.

When the requested deliverable needs source/model equivalence, a replacement,
translation or backing swap, retrieve
`agent-skill --reference references/reconstruction.md` for its acceptance
procedure. Its counterexample exercise and original/UIL/target gates are not
prerequisites for exploratory labels, a writer probe or a live-original harness.

For array/loop state and browser graphics/input, see
[bounded-memory browser reconstruction](UDC_MEMORY_BROWSER.md). Its strict
memory UIL and selected per-function Wasm/WebGPU backings are separate from the
scalar food profile. The Snake study checks original instructions, real input,
complete rasters and guarded state commits; finite comparisons are scoped in
its receipt.

For a native macOS ARM64 window over the same memory UIL, see
[native memory reconstruction](UDC_MEMORY_MACOS.md). The native compiler and
AppKit adapters have separate execution and input/view qualification gates;
source selection target metadata remains provenance.

For Windows x86/Win64 and Linux x86-64/X11 shells over that same memory UIL, see
[native desktop reconstruction](UDC_MEMORY_DESKTOP.md). Source emission,
compilation, immutable artifact admission and native input/view qualification
are separate gates; Wine execution does not qualify Microsoft Windows itself.

For a genuine Win16 NE shell, see [segmented memory reconstruction](UDC_MEMORY_WIN16.md).
It retains the same logical u32 arena, cuts and selectable RNG regions through
paged storage, C89 blocks, native far-buffer file transfer and streamed GDI/RGBA.
Use its explicit emit/compile/seal route and qualify source, artifact, native
boundary and original/composed behavior separately. A supported Wine 11 route
does not establish original Windows 3.x or whole-game compatibility.

## Discover commands and bundled skills

The following commands are a menu for first use or a specific missing capability,
not a sequence to repeat before each investigation. Retrieve only the reference
needed for the next operation.

For the DOSBox-X migration, read [native QEMU DOS](DOS_QEMU_MIGRATION.md) and
run `fdisbull dos-migration`. `qemu-dos` supports raw disks and original COM/MZ
projects with a FreeDOS component or separate `--dos-boot-image`.
The `debug-dos-process` response reports the
observed PSP, source map and exit/TSR lifecycle. Read the maintained
[handoff log](DOS_QEMU_HANDOFF.md) before continuing a migration slice.
The [local default candidate](DOS_QEMU_DEFAULT_CANDIDATE.md) uses native QEMU
for new COM/MZ launches. Use `--backend dosbox` to select DOSBox-X explicitly.
`dosbox-qemu` still runs DOSBox inside Linux/QEMU.
`doctor --backend qemu-dos` exercises an authored boot
fixture; actual DOS, driver and game qualification are separate gates.
For the explicit native `qemu-agi` raw LOGIC and resource-package pilot, see
[QEMU AGI](QEMU_AGI.md) for import, JSON observation and its evidence limits.
It is separate from `scummvm-agi`.
For an owned QEMU machine or CHIP-8 session, `debug-diagnostics` reads a bounded
range of the private native diagnostic log. Start with `run` and optionally
`limit` (1..16384 bytes); continue with the returned `next_cursor` as `cursor`
and the returned `identity`. The response contains exact bytes in `hex`, the
observed file `size`, and the native exit code when available. The identity is
required for a nonzero cursor and changes when the owner is replaced. This is
native process output, not a guest execution trace; depending on the transport
it may also include QEMU stdout. Treat its contents as private. A closed owner
may have already removed its temporary log. The optional `timeout_ms` bounds
owner-lock admission and the read; the default is 10000 ms.

`debug-cpu-inventory` inspects QMP's target, CPU inventory and machine status
for the same backends, with an optional `timeout_ms`. It gates target-enum
queries against the producer schema and can use an exact-type QOM CPU child
fallback. It returns observed CPU paths and producer fields without inferring
registers or architecture-specific address semantics. Its queries are
sequential, not an atomic snapshot of a running machine. The
`native_cpu_inventory` capability starts as null, records the result of an
inspection and returns to null when the owner is replaced.

The [timing guide](DOS_QEMU_TIMING.md) covers explicit host clock auto-sync,
modeled retrace waits, generation-checked input at the next retrace edge,
native single-chord `keyboard.press` under `virtual_keyboard_press`,
bounded US-layout `keyboard.type` under `virtual_keyboard_type`, and physical
`mouse_button_click(button='left', *, hold_ms=80)` under `virtual_mouse_click`.
Inspect each capability before using it. Input arms remain passive and need
explicit bounded execution; an interrupted press retains its delivered prefix
and any held leases for explicit recovery. Text entry uses the same recovery
policy, with separate lifetimes for repeated keys and gaps between characters.
The eighth native patch adds the mouse pair: down after 2 ms, then a separately
synchronized release `hold_ms` after the actual down callback. Use JSON
`debug-mouse-button-click` or script `mouse.button-click`; an explicit
`clock_sync_step()` can supply one bounded execution attempt. No movement is
requested, but prior mouse accumulators and external button state can affect
packets. Check the [coordinate mouse scope](DOSBOX_QEMU_CAPABILITY_INVENTORY.md)
for the required driver and frame evidence. Use `fdisbull dos-migration
--surface debug-click` for the current qualification.

For sparse image observations, inspect `renderer_probe` and use
`display_probe(points, *, window=None, update_id=None, timeout_ms=1000)`, JSON
`debug-display-probe` or script `display-probe`. The ninth native extension reads
up to 256 ordered RGB samples from an existing retained renderer publication.
The optional window/update pair rejects stale identity without refreshing or
running the guest. It does not supply the mode/frame/state identities required
by legacy `frame_probe`, coordinate clicks or scene readiness. See the
[publication probe contract](DOS_QEMU_MIGRATION.md#probe-sparse-pixels-from-one-retained-publication).

For a DOS program that enters protected/v86 mode, read
[protected-mode input, explicit RAM and native checkpoints](DOS_PROTECTED_RUNTIME.md).
For explicit full-machine recovery after source ownership changes, use the
separate [owned-machine checkpoint contract](DOS_OWNED_MACHINE_CHECKPOINTS.md).
For a qualified stopped embedded LE view, use the distinct
[source checkpoint and capture-only history APIs](DOS_LE_SOURCE_CHECKPOINTS.md).
Keep guarded live RAM edits separate from edited-checkpoint interventions;
queue acceptance alone does not prove game input consumption.

For repository CI and original GitHub/local-hub/GitLab propagation, first read
[CI coordination](CI_COORDINATION.md). Original GitHub (`origin`) is primary;
keep local Git and GitLab (`brewster-jennings-group/fdisbull`) synchronized,
and use `scripts/ci_status.py --host gitlab.com --repo brewster-jennings-group/fdisbull`
in cache-only mode by default.

```text
fdisbull --version
fdisbull capabilities
fdisbull macos-snapshot com.example.authorized-app
fdisbull methods
fdisbull agent-skill --list
fdisbull agent-skill --index
fdisbull agent-skill --reference SKILL.md
fdisbull agent-skill --skill write-gamefaqs-guide --index
fdisbull agent-skill --skill write-gamefaqs-guide --reference SKILL.md
```

`capabilities` reports the imported copy's bounded analysis, debugger, C and
UIL support, provider hashes and dependency detection without launching tools
or targets. It is unreleased in this source. Read [capabilities](CAPABILITIES.md)
before treating dependency presence as working support. `doctor` is a separate
explicit runtime acceptance test. `methods` lists the JSON methods and keeps
long signatures concise so discovery fits the default output budget. Use
`fdisbull methods --method debug-step` or send
`{"method":"help","params":{"method":"debug-step"}}` for a full description.
`fdisbull methods --details` (JSON `help` with `{"details":true}`) returns every
description and may use a private output artifact. Some language operations
appear only as `cli:` interfaces in the capability report.

On macOS 14+, `macos-snapshot` observes running-app, accessibility and display
state without input or permission prompts. `macos-session` records a private
capture journal; `--live` explicitly enables declared menu/preference actions.
Select a display and CoreGraphics global logical rectangle from the snapshot,
including negative origins. Read [reversible native capture](MACOS_REVERSIBLE_CAPTURE.md)
before a live operation or `macos-session-recover`. Never reopen an unrelated
app or treat failed capture as permission to repeat an uncertain action.
`agent-skill --list` returns the small skill catalogue. Use `--skill` to select
one, then `--index` to list its references and their purposes without fetching
their text. Choose a reference and retrieve it with `--reference`.
Omitting `--skill` preserves the `fdisbull-investigate` selection and its
existing response format. `--list` cannot be combined with `--skill`, `--index`
or `--reference`; `--index` and `--reference` are mutually exclusive.

`agent-skill` returns the selected packaged instructions and references as JSON.
It reads no project and does not register or install a skill into an agent's
own discovery directory. Fetch a single resource when needed:

```text
fdisbull agent-skill --reference references/analysis-approach.md
fdisbull agent-skill --reference references/workflows.md
fdisbull agent-skill --reference references/scenes.md
fdisbull agent-skill --reference references/runtime-navigation.md
fdisbull agent-skill --reference references/udl-uil-udc.md
fdisbull agent-skill --reference references/common-uil.md
fdisbull agent-skill --reference references/recovery-research.md
fdisbull agent-skill --reference references/semantic-contracts.md
fdisbull agent-skill --reference references/scene-recovery.md
fdisbull agent-skill --reference references/formats-and-media.md
fdisbull agent-skill --skill write-gamefaqs-guide --reference references/evidence-and-provenance.md
fdisbull agent-skill --skill write-gamefaqs-guide --reference references/routes-and-discoveries.md
fdisbull agent-skill --skill write-gamefaqs-guide --reference references/formats-and-engine-reuse.md
```

With a source checkout, the bundled files are under
`src/fdisbull/skills/fdisbull-investigate/` and
`src/fdisbull/skills/write-gamefaqs-guide/`. The same projectless JSON method
accepts `{"method":"agent-skill","params":{"list":true}}` or
`{"method":"agent-skill","params":{"skill":"write-gamefaqs-guide","reference":"SKILL.md"}}`.
Skill names and reference paths are restricted to the published catalogue and
the selected skill's index.

The current JSON protocol has a
one-shot `request` command and a retained `serve`/`debug` session; a one-shot
request cannot keep a live emulator attached.

The full skill may exceed the inline response budget and return an output
artifact reference. Prefer the index and one selected guide for routine work;
use the output retrieval commands below when a complete export is needed.
The analysis-approach guide helps choose what to investigate next, including
actor, item, interaction and text-projection dependencies.
For the preserved Genesis-to-NES research and its native ARM64 successor, see
[the handoff](GENESIS_NES_RESEARCH_HANDOFF.md) and
[native Shadowrun output](SHADOWRUN_MACOS_ARM64.md). Select
`shadowrun-ai-build --target macos-arm64` for the same bounded model on a Mac.
For the separately recovered SNES opening-scene movement study, see
[SNES native transfer](SHADOWRUN_SNES_MACOS.md). Its `shadowrun-snes-build`
command uses the exact caller-owned SNES ROM, WRAM and save-RAM capture; it is
a prepared source-specific profile, not a whole-ROM conversion command.
The semantic-contract guide connects intent, effects, time and projection loss;
the scene-recovery guide starts UIL extraction from required scene elements and
bounded source dependencies. The formats/media guide covers input mapping and
qualified media reduction.

Use `write-gamefaqs-guide` to turn established investigation results into a
human-readable review, route or mechanics reference. Cover recovered unused code,
bugs, cheats, easter eggs, event probabilities, alternate paths, speedrun rules
and completion goals. Include recovered file/media specifications and qualified
engine/interpreter reuse across related games. It preserves release boundaries,
attributes external sources, and separates supported knowledge from unknowns.
Its templates and research guidance do not implement a game-guide
generator, play through a game, or submit anything to GameFAQs. Return to the
investigation skill for unresolved behavior that materially affects the review.

The installed-package gate supports the same selection. Its default remains
the investigation skill:

```text
python scripts/check_agent_skill.py --python /path/to/installed/python --skill write-gamefaqs-guide --output /private/guide-skill-receipt.json
```

For EGM investigation, give each worker one bounded question, the relevant
dossier claims/evidence, a recipe and a useful return condition. Publish partial
findings and newly unlocked tasks; a blocked dependency does not stop independent
work. One owner controls a live guest while other workers read its immutable
artifacts. The [cold-agent skill evaluation and Elephant-Goldfish Method](COLD_AGENT_EGM_BENCHMARK.md)
records a controlled benchmark; blind/NO-WEB arms and challenge probes are not
mandatory gates for ordinary collaborative investigation.

## Reuse media readers

Run `fdisbull media-modules` to discover shipped parser APIs, dependencies and
limits. `media-inspect` inventories classic MZ header/module/opaque-tail ranges
or a selected AGI v2 resource; `media-extract` copies one member to a new private
directory outside Git. Both return source/member hashes without inline target
bytes and never execute inputs. Existing `gog-list/gog-unpack` and AGI picture
APIs remain available through the catalog. Read the packaged specification with
`fdisbull agent-skill --reference references/media-modules.md` before recovering
missing tooling or extending an adapter. For KINT `.KE` header/body ranges and
Sherlock 7 PNG tile/button/overlay sheets, read
`fdisbull agent-skill --reference references/kint6-sherlock7.md`.
The PNG profiles support named crops or `--member all`, retain pixel rectangles
and raw RGBA hashes, and share the private-output policy. This does not unpack compressed DOS
executables or establish the purpose of their trailing bytes.

For a closed native AVI recording, `fdisbull capture-audit CAPTURE.avi --output
/private/run/audit --every 4 --html` hashes every decoded frame and exports a
sample with original timestamps for slower review. Its output parent must be
private and outside Git. Inspect a useful frame directly when seeking a visual
lead; run the full audit when the question concerns recording integrity,
completeness or timing. Video timestamps do not supply guest ticks or input alignment. The
[capture-audit guide](TAS_CAPTURE_AUDIT.md) covers the Python/JSON interfaces,
budgets and failed-run diagnostics.

## Choose a route

### Identify an unfamiliar file or prepare a movie variant

Start with `fdisbull file-identify /private/input` and `fdisbull format-modules`.
The common format-module catalog records signature/header facts and links to
implemented readers. `--catalog /private/formats.sqlite` persists those facts
for later sessions. Unknown formats, header recognition, supported image views
and decoder limitations are separate results; a filename extension is not proof.
The older `identify` command retains its binary-header response contract.

For one game or a collection, use `intake-inventory /private/game-a
/private/game-b --catalog /private/formats.sqlite`, with a private
`--output-artifact-dir` for larger reports. The same per-file kernel returns a
bounded filesystem inventory and grouped recovery queue. Containers and embedded
media remain unexpanded. Catalog persistence requires complete alias-safe
enumeration; incomplete walks report in-memory-only catalog use. See
[media coverage and recovery](INTAKE_MEDIA_COVERAGE.md) for observed families,
DinoPark's proprietary formats and FLI/FLC/VID/IDX distinctions.

For a bounded native SMK2 framing variant, use `fdisbull media-inspect INPUT
--adapter smacker`, then `fdisbull smk-frame INPUT /private/new-output`.
This retains opening/ending images and complete embedded audio, with native hold
frames between. Full independent decoding is required; original-game playback
and seeking remain separate checks. Fetch
`agent-skill --reference references/file-formats.md` for limits and examples.

For old Interplay MVE framing and Castles II SLB audio, read
[the media contract](CASTLES2_MEDIA.md). `mve-frame` preserves the original
codec family, audio and logical timing, with independently checked retained
images and a bounded ending-reference recovery. `media-inspect --adapter
castles2-slb|castles2-slb-playback` separates directory structure from the explicit
original driver profile; selected WAV exports require `--slot` and
`--playback-profile`. Original-game acceptance is a separate gate.

For DinoPark resources, `media-inspect --adapter dinopark-act|dinopark-pic|dinopark-abt`
uses the shipped bounded decoders. `media-decode` exports selected private PNG/WAV
results with explicit palette/timing adapters. See
[DinoPark media modules](DINOPARK_MEDIA_DECODERS.md) for native comparison scope
and the byte-decoder contract. [Animation and playback](DINOPARK_ANIMATION_PLAYBACK.md)
adds sequence inspection, explicit-tick simulation, the original DigPak/SBPRO
timing profile and separately built bounded mixer capture. Keep requested PCM
timing, device timing and actual gameplay graphics/sound observations distinct.

### Intake a collection or a single addition

Use [collection intake](TARGET_COLLECTION_INTAKE.md) for the common per-artifact
workflow, source/member identities, unsupported formats and version decisions.
Inventory the batch before choosing programs, preserve learner/oracle separation,
and compare extracted hashes with the current private roster. An exact repeat
adds provenance rather than another program copy. A different release gets its
own original artifact before any snippet/layer relationship is proposed.

Identification, extraction, image loading, bounded analysis and native execution
are separate observations. Use a qualified archive/filesystem reader outside the
tool where needed; inspect the installed commands before assuming support.
Unknown formats remain catalogued inputs with an explicit capability gap.
The bundled `references/formats-and-media.md` carries the portable summary.

### Compose a new program from recovered or authored blocks

Use [the common indexed UIL contract](COMMON_UIL_CONTRACT.md) for the additive
`uil-*` methods. UIL references typed zero-based variable/constant slots;
presentation binds values/resources and orchestration selects exact catalog
implementations through owned call shims. The initial single-instruction
fallback admits decoded register MOV/INC/ADD/ADC, not arbitrary native execution.
Recoverable groups retain their children; a group label alone grants no semantic
or execution authority. [Conformance](COMMON_UIL_CONFORMANCE.md) demonstrates
mixed-source reconstruction, food arithmetic and Snake memory-model migration.
Run generated code and qualify original/source correspondence separately.

For [native common UIL](COMMON_UIL_NATIVE.md), `uil-link` resolves exact module
versions/types/ABI and nested providers before `uil-compile` builds a selected
macOS ARM64, Linux x86-64 or Win64 realization. `uil-components` describes finite
cascaded choices. Use `--source-only` for another prepared environment, then
`uil-build` or `uil-seal`; media services remain planned effects. Register-copy
pruning retains source children, logical slots and step charges.

### Inspect an executable without running it

When source is available, use the separate [source catalog](SOURCE_CONCEPT_SEARCH.md)
and `source-*` JSON methods to retain revisions and search across editions.
The bundled `references/source-and-concepts.md` gives the portable workflow.
Source names, spelling occurrences and similarity do not automatically become
native symbols, resolved variables or equivalent code.

```text
fdisbull identify /path/to/program
fdisbull rom-inspect /path/to/console-cartridge-or-sega-data-track
fdisbull disc-inspect /path/to/disc.cue
fdisbull inspect /path/to/program
fdisbull import /path/to/program /path/to/analysis.fdb
fdisbull analyze /path/to/analysis.fdb --max-instructions 10000
fdisbull analysis-status /path/to/analysis.fdb
fdisbull functions /path/to/analysis.fdb
fdisbull disasm /path/to/analysis.fdb --address 0x1000 --lines 40
```

For DOS COM files, select `--image com` explicitly when importing. A suffix
alone does not establish the file format. Analysis limits may leave work
pending; inspect status and do not call a budget stop complete. `render` exports
from saved project state without operating a GUI.

For a macOS ARM64 executable, select the `arm64` Mach-O slice explicitly and
keep the FDB and original file private. The 0.29.0 candidate includes exact ARM64
`code-backings`, source-bound `ghidra-arm64` instruction/C diagnostics and a
one-stop `macos-observe` LLDB launch. Read
[macOS ARM64 analysis](MACOS_ARM64_ANALYSIS.md) for commands, source hashes,
static/runtime address separation and the still-unimplemented app-level UIL
export.

DOS `.SYS` device headers, mixed-width LE driver objects and QEMM-configured
full-machine observation have a separate
[driver workflow](DOS_DRIVERS_AND_QEMM.md). Use `--image sys` for Strategy/
Interrupt roots, `le-driver-inspect` for object inventory, and `qemm-profile`
for actual boot-image configuration evidence. None establishes resident
installation or native game compatibility by itself.

Miles AIL 2 driver libraries (often `.ADV`) are recognized by validated bytes
and expose named exports and a bounded descriptor candidate. They import
automatically or with `--image ail`; addresses remain module-relative and no
runtime driver is installed. Use `dos-services --vector 0x66 --ax 0x688` to
describe a DIGPAK call, or `--ax 0x702` for MIDPAK. Stored DOS disassembly uses
the same names when AX is known, retaining unverified-handler and unknown-outcome
qualifications. See [DOS audio drivers](DOS_AUDIO_DRIVERS.md).

### Observe a real DOS target

```text
fdisbull debug /path/to/analysis.fdb \
  --executable /path/to/compatible-dosbox-x \
  --game-dir /path/to/game \
  --backend dosbox
```

The backend must be separately prepared and compatible with the requested
features. The debugger binds the executable and mapped version to the project;
use the original files and version the user selected. Drive ordinary guest
input, then verify that the target consumed it and produced the claimed state
change. `--dot-mode` only requests a compatible watch window; headless remains
the default. See `docs/DOSBOX_DEBUGGER.md` for detailed launch and command usage.

For PE or machine-level work, use the backend, kernel and runtime inputs
documented for that interface. Do not assume DOS options or address mappings
carry over.

### Keep a live guest while adding Z actions

Use `z-controller` when an investigation needs a growing set of executable
target actions in one retained Project/DebugSession:

```text
fdisbull z-controller /private/work/analysis.fdb --backend dosbox \
  --executable /path/to/compatible-dosbox-x \
  --game-dir /private/work/game \
  --actions /private/work/actions.py \
  --root /private/work --spatial-mode assisted
```

For Rust-DOS, select `--backend rust-dos` and the matching executable.
Add `--deterministic` for native guest-time stops. A compatible fork accepts
`--native-extensions`. The [Rust-DOS controller guide](../experimental/rust-dos/README.md#keep-a-z-controller-open)
describes the ready event, supported actions and screen checks. Use `list`
before reusing a captured DOSBox-X recipe.

For a recipe shared by both DOS debuggers, use `session-status`,
`session-press`, `session-keyboard`, `session-save` and `session-restore`.
Give input time to settle with an explicit `run`. Each controller must
create its own save. [The keyboard example](../experimental/rust-dos/README.md#replay-input-and-a-checkpoint-on-either-dos-debugger)
shows the requests and what each observation establishes.

The explicitly selected action file is **trusted arbitrary Python**, not recovered
game data or a sandbox. A minimal authored `actions.py` is:

```python
def look(ctx):
    return ctx.frame()

ACTIONS = {
    "look": {
        "handler": look,
        "description": "Capture the original guest's current frame",
        "entry": "owned guest available",
        "next_state": "current frame retained as an artifact",
    }
}
```

Send JSON lines to the same running command:

```json
{"id":1,"verb":"list"}
{"id":2,"verb":"look"}
{"id":3,"verb":"run","params":{"guest_ms":250,"timeout_ms":3000}}
{"id":4,"verb":"call","params":{"method":"state.get_registers","params":{}}}
{"id":5,"verb":"close"}
```

The outer `params` supplies handler arguments; the inner `params` in `call`
supplies backend arguments. There is no `invoke` envelope or `args` key.
`list` describes action contracts; read the selected handler's signature for its
parameters. Response timings cover each complete request. The ready event's
controller-start timestamp includes project/backend initialization, but not
interpreter startup; record an external dispatch/process timestamp for end-to-end
comparisons and include time between requests.

The controller reloads the selected action file from its current bytes for each
action/list request; the guest and `ctx.state` persist. Add a menu or globe handler
as soon as its input and outcome work, then compose handlers with
`ctx.invoke("action-name", **params)`. A composed request uses one loaded generation.
Entry/next-state metadata is descriptive: the handler checks the actual target
state and returns the observed result. Imported helpers retain normal Python
import caching; only the selected action file is automatically reloaded.

Use `ctx.run(guest_ms=..., timeout_ms=...)`, `ctx.frame(output=...)`, or the
complete supported backend response from `ctx.call(method, params)`. The reserved
JSON verbs `run`, `frame` and `call` expose these same helpers. Shared native DOS
helpers live in `fdisbull.z_dos`; `ctx.dos_click(...)` uses its bounded built-in
INT33 recipe while preserving driver/mode guards. Reuse that helper instead of
transcribing the input mechanics. Raw reads can feed a collector directly;
return compact candidates and retain only the bytes/artifacts its next consumer
needs. Failed requests keep the session for inspection; they do not roll back
guest effects. `close`, EOF or stream failure closes the owned guest and project.

Once serializer caller ranges and register arguments are known, use
`ctx.serializer_candidates(ranges=..., serializers=..., code_base=...)` or the
reserved JSON verb `serializer-candidates`. For example, a known x86-32 file writer
whose pathname, buffer and length arrive in EAX, EDX and EBX can be described as:

```python
facts = ctx.serializer_candidates(
    ranges=[(save_start, save_end)],  # absolute half-open code range
    serializers=[{"entry": file_writer, "operation": "write",
                  "filename": "eax", "buffer": "edx", "length": "ebx"}],
    code_base=code_base,
)
```

This bounded analysis reads original instructions and string references without a
game filename catalogue. It returns callsites, filename candidates, direct buffers
or pointer-global identities, observed lengths, matching filename families and
unresolved facts. A pointer-global address identifies the slot holding a pointer,
not the destination buffer itself. A nearby suffix does not prove full path
construction. Reader lengths stay unknown when their ABI supplies none.
`bounded_complete` describes the configured analysis range, not complete game
state recovery; budget stops and unsupported facts remain explicit. Static readers
can use `fdisbull.serializer_candidates.extract_serializer_candidates` with their
own mapped-byte reader. Give each worker the relevant family and unresolved fields.
The JSON verb defaults to paired reader/writer summary rows with hexadecimal
addresses, observed write lengths and linked unknowns. The full numeric result is
retained in `ctx.state['serializer_candidates']` and
`evidence/serializer-candidates-{monotonic_ns}.json`; each call retains a distinct
file and the reply includes its `path`. An explicit `output` selects a path and
may overwrite it; use `"summary":false` for the full
inline result. Relative output paths use the controller root. Python
`ctx.serializer_candidates(...)` still returns the raw numeric schema by default;
`summary=True` selects the compact view and `output=...` also retains a file.
Extraction runs once; summarizing adds no native reads or inferred pointee.
`summarize_serializer_candidates(result)` also summarizes retained results.

For an offline record census, JSON `record-rows` similarly retains the full
requested rows in `ctx.state['record_rows']` and `evidence/record-rows-{monotonic_ns}.json`, while
returning `complete`, `record_count`, `returned_rows`, `next_row`, bounded name and
byte previews, and `path`. Its default `limit=256` can collect a 250-row file in
one request without printing every raw row. A smaller requested slice stays
explicitly partial. Default output paths are distinct per call. Set `output`
for a caller-selected path (which may be overwritten) or `"summary":false`
to return all requested row bytes inline. Python `ctx.record_rows(...)` keeps its
raw default; neither wrapper repeats the file read to prepare its summary.

For a previously qualified flat32 DOS call boundary, use
`fdisbull.z_dos.reach_flat32_boundary(session, address, selector)`. It reacquires
the actual protected selector before creating its execution breakpoint: creating
a protected-mode segmented address during a real/v8086 service would resolve it
incorrectly in the native backend. It checks its own breakpoint and stops on other
debugger events. The target action still checks its call-frame prerequisites before
invoking original code. A scene label alone is not that check.

### Inspect scenes or qualify movement

Use a scene revision for screenshot context, object recognition, readiness and
guarded clicks. Use a spatial-map revision for game-unit coverage, actor
footprints, obstacles, hazards, portals and interaction zones. Native movement
still uses the original guest input. A candidate route is not proof that the
engine follows it. Read `docs/SCENE_NAVIGATION.md` and
`docs/SPATIAL_MAPS.md`, then load the matching `scenes.md` or
`runtime-navigation.md` skill reference.

### Use a text interface

For a local authored slice, install or run the independent player from a source
checkout:

```text
python -m pip install ./player
python -m fdisbull_player --package /path/to/slice.json
python -m fdisbull_player --package /path/to/slice.json --live \
  --save-dir /path/to/private-checkpoints
```

This player evaluates a declared JSON slice; it is not a native-game emulator
or a recovered interpreter. `--live` checkpoints turns, but successful
checkpointing does not establish that a package models an original game.
Read `docs/TEXT_PLAYER.md` and `docs/PLAYER_LIVE.md`.

For a qualified debugger-backed projection, start the local host:

```text
fdisbull text-host /path/to/private-host-config.json \
  --spatial-mode physical
```

Connect `fdisbull-player --connect HOST:PORT` to the host endpoint it reports.
The backend must be supplied in the private configuration along with the
project, game directory, projection and qualified runtime witnesses. The
line-oriented loopback protocol has no authentication or encryption; use it
only in a trusted local environment. Select `physical`, `assisted` or `story`
explicitly. `--fair-play` locks the host to physical movement and is a voluntary
policy, not an anti-tamper boundary. See `docs/TEXT_PROJECTION.md` and
`docs/SPATIAL_MAPS.md`.

### Test shared interaction scenes with Z

Install the core tool and the separate player from the integration candidate.
From a checkout, the authored key-and-gate example runs as follows:

```sh
PYTHONPATH=src:player python -m fdisbull_player \
  --backend-command "python -m fdisbull.il_scenes examples/z/key-and-gate.json" \
  --backend-timeout 3
```

Try `look`, `take key`, `use key on gate`, `n` and `look`. With installed
packages, give the service a private scene document you supply; the example
directory is checkout-only. The player can be installed without the core;
the selected scene service needs its own matching core environment. Commands
are passed without a shell. Public observations stay partial and omit private
programs and evidence. Use `--quiet` for bounded external-driver runs with
full results kept in the private transcript. See [Z scenes](Z_SCENES.md).

### Play the original-backed DinoPark provider

With the core and player installed in the same selected Python environment:

```sh
fdisbull-player \
  --backend-command "python -m fdisbull.dinopark_z --game-dir /private/game --backend /private/backend/dosbox-x --work-dir /private/new-z-run" \
  --backend-timeout 60
```

The work directory must be new, outside Git and separate from the qualified
original. Try `look`, `go bank`, `repay loan`, `borrow loan` and `go office`.
The provider first emits and verifies the original game through the v0.23 UDC;
the native engine supplies effects. Its private receipts distinguish action
completion from shutdown and interrupted/unknown outcomes. Use native `save
park` for durable park persistence; live engine checkpoints have a separate
ownership and resource-identity contract. Keep game files and evidence private.
See [DinoPark Z](DINOPARK_Z.md) for the tested opening route, native requirements,
partial coverage and remaining untested cases.

For ordered scene commands, the separate player's `--batch-plan` and
`--batch-journal` flags retain progress before dispatch. Use a qualified
session-bound provider and the JSON operations in [batch recovery](Z_BATCH_RECOVERY.md).
Resuming a partial action requires both the plan and provider to authorize the
continuation. A successful acknowledgement is not proof that the original
intent completed: current partial steps remain paused. Never replay the
original action to repair missing evidence.

### Preserve Zork IR or recover a qualified action

```text
fdisbull zork-uil /private/ZORK1.DAT --output /private/zork.ir.json.gz
fdisbull zork-intents /private/ZORK1.DAT --ir /private/zork.ir.json.gz \
  --output /private/zork.intents.json.gz
fdisbull-player --intents /private/zork.intents.json.gz \
  --checkpoint /private/zork.progress.json
```

The executable Word16 format retains interpreter operations; its legacy `uil`
name does not make it recovered game intent. The qualified intent producer
binds one edition's source operations to semantic rules and keeps everything
unhandled as explicit IR. Generated packages and checkpoints retain story
data, so they must remain private. See [Zork IR](ZORK_UIL.md) and
[intent recovery](ZORK_INTENTS.md). On a fault, inspect completed effects and
interrupted-effect uncertainty; the CLI preserves the prior successful
checkpoint. A transcript-write failure is a separate delivery failure.

### Recover named Zork scenes and direct rules

```text
fdisbull zork-scenes /private/ZORK1.DAT \
  --intents /private/zork.intents.json.gz \
  --output /private/zork.scenes.json.gz \
  --uil /private/zork.scene-rules.json \
  --dispatch /private/zork.rule-links.json \
  --udl /private/zork.scene-definitions.json.gz
fdisbull-player --scenes /private/zork.scenes.json.gz \
  --checkpoint /private/zork.scene-progress.json
```

This retains the supplied intent/IR package and adds executable, address-free
scene rules plus direct named-handler links. Conditions and doors are read live;
the source's packed target values are resolved during production. The compatibility
adapter skips admitted selector operations and on-foot relocation instructions.
Changed or unqualified source dependencies use an explicit residual path.
The scene checkpoint binds the full new package. See [the scene contract](ZORK_SCENES.md)
for actual effect boundaries, unresolved handler bodies and source-qualified scope.

### Inspect interpreted game data

For a checksum-qualified raw Z-machine v3 story, including the supplied Zork I
edition, use the source-bound processor without a native project or emulator:

```text
fdisbull story-info /path/to/ZORK1.DAT
fdisbull zmachine-disasm /path/to/ZORK1.DAT --max-instructions 40
fdisbull zmachine-analyze /path/to/ZORK1.DAT --max-instructions 10000
```

The first query lists a source-order instruction slice; the second follows
candidate direct control-flow edges from the initial PC. Use `--address` for a
different listing start or repeat `--entry` for explicit graph roots. Read the
returned `complete_scope`, unresolved transfers, issues and budget frontier.
Even a drained static worklist does not establish runtime reachability or game
intent. Story offsets never become native interpreter addresses or `.fdb`
instruction rows. See [Z-machine processor](ZMACHINE_PROCESSOR.md) for the Python
interface and the distinction from executable IR and game-intent UIL.

For one AGI 2.917 logic resource in an uncompressed version-2 LOGDIR/VOL set:

```text
fdisbull agi-logic /path/to/LOGDIR /path/to/VOL-directory 1 \
  --profile 2.917 --max-instructions 1000
```

This is a bounded, read-only partial decoder. It does not show that the game
loaded or executed those bytes. To claim runtime behavior, qualify the resource
mapping and trace interpreter fetch, branch conditions and effects. See
`docs/AGI_LOGIC.md` and the interpreter section of `methodology.md`.

For direct guest inputs, `fdisbull decoder-modules` lists the explicitly
registered AGI, Z-machine and KINT 6 front ends. `module-analyze` reads their source
instructions without a native project; `module-lift` provides the first narrow
AGI state projection into shared UDL/UIL. See [decoder modules](DECODER_MODULES.md)
for commands, source identities, required state witnesses and unsupported cases.
Choose the actual guest language before spending effort on the interpreter's
ASM; qualify runtime effects separately.

For an original-game route and reusable scene example, see the
[KQ1 bridge-corner investigation](AGI_BRIDGE_CLIP.md). Its fresh-game collector,
source-linked predicate observation and separate scene exporter have distinct
checks. The companion collision scanner proposes bounded static candidates;
it does not certify safe movement or glitches.
The [mushroom-island follow-up](AGI_MUSHROOM_CROSSING.md) combines a qualified
crossing with a normal parser command and separate native score/inventory
observations, then exports the observed route to the shared Z player.
The [leprechaun-cave follow-up](AGI_LEPRECHAUN_ROUTE.md) adds preparation,
range-sensitive parser input, the original shield writes and handler return,
and the game's shrink/regrowth sequence. Its exporter requires complete
observations and exposes the carried inventory in the separate player.
The [gnome/key and chest segment](AGI_GNOME_GIANT_ROUTE.md) adds a reusable
native-checkpoint continuation, an explicit origin receipt and eight guarded
text actions. Keep the prepared checkpoint, full single-session observations,
source-bound writes/returns and player verification as separate gates. A
scratch variable can be stale: the chest example observes the original
distance operation inside the command before continuing its effects.
The [dragon and mirror route](AGI_DRAGON_MIRROR_ROUTE.md) qualifies eight
fresh-game actions through a safe surface return. It adds source-bound water
consumption and mirror pickup, pretyped input with guarded movement, and a
coast-tolerant exit corridor. End short handler traces before blocking dialogue
and observe later score effects separately. A physical priority-plane flag is
not a story-state label: the underwater example binds actual PIC52 baseline
classes, swimming state and carried water. Its separate Z scene checks all
44 modeled native fields plus phase; original-game timing remains outside it.
The [boundary follow-up](AGI_BOUNDARY_EXCEPTIONS.md) derives thin complement
bands from paired AGI position predicates. Keep source candidates, picture
clearance and native reachability separate. Independent checkpoint forks
confirm the dragon rule at rows 166/167; other points remain unqualified.
For off-screen objects and scrolling margins, use the
[coordinate-domain audit](SCENE_COORDINATE_DOMAINS.md). Store its descriptor
with the scene/map, then call `debug-scene-domain-audit` or
`debug-spatial-domain-audit`. Expected mechanisms retain layout notices and
never grant movement or teleport authority.
The [bottom-row bridge follow-up](AGI_BRIDGE_BOTTOM.md) shows a complete bounded
source-candidate → ordinary-input witness → standalone scene workflow, including
expected border/room-initialization stages and the one-row-higher control.
Use the [shared controller and receipt helpers](BOUNDED_NATIVE_SCENES.md) when
authoring another native investigation. Keep the source-specific state/stop
policy in the adapter; routine saved scripts continue to use their existing API.
For video-led route research, the [Robb TAS reconstruction](research/kq1-robb-9.89/ROUTE.md)
keeps visible key highlights, inferred directions and unknown dispatch separate.
Qualify those proposed actions in the original game before using them as evidence.

### Compare console instruction proposals

Use `rom-inspect` / `disc-inspect` for container facts first. When a payload's
load mapping has independent evidence, `rom-disasm` can decode a bounded SH-2
range with Capstone, Ghidra or saturn-recomp. Supply the address mapping file
offset zero; keep extracted files and returned instruction bytes private.
`--mode word-scan` tests aligned words independently, including data hypotheses.
Neither mode discovers executable code or updates a native project. See
[ROM-to-ASM](ROM_ASM.md) for external engine setup, the shared output contract,
the Civilization Saturn comparison and the known Capstone CPU-profile issue.

### Generate a bounded native console cartridge

`console-udc-targets` lists the common NES/Genesis UIL profile. Compile an
authored script with `console-udc script.uil.json --target nes --output
/private/new-cartridge --display-variable '$x'`; change only `--target genesis`
for a Genesis cartridge. Outputs must be new directories outside Git.
Both modules emit native CPU and console startup code. See
[console UDC](CONSOLE_UDC.md) for the supported arithmetic/condition subset,
workload limits and real emulator results, including a bounded Genesis ROM →
UIL → NES test. This does not automatically recover a commercial game's UIL.

For the reviewed full Miniplanets profile, `rom-game-lift ORIGINAL_ROM --output
/private/new-uil` exports procedural game/audio UIL. `console-udc
/private/new-uil/program.uil.json --target nes --region ORIGINAL_ROM
--cc65-root /private/tools/cc65 --output /private/new-game` compiles the same
rules into a banked NES cartridge. See the [full-game contract and measured
qualification](MINIPLANETS_FULL_GAME.md); original data remains external and
this source-bound profile is separate from arbitrary ROM decompilation.
For a locked game/audio/presentation/PSG export with repeatable native builds,
use `genesis-replay-export ORIGINAL_ROM --target nes --cc65-root TOOLS --output
/private/new-bundle`. Select `--target genesis --m68k-root TOOLS` to compile
the full procedural game back to Genesis. `genesis-replay-source` reports
whether an intake has a reviewed semantic profile; parsing alone is insufficient.
See [Genesis UIL replay](GENESIS_UIL_REPLAY.md) for build/replay commands,
tool trust and the target-specific validation limits.

For a post-compilation two-game NES cartridge, discover
`nes-multicart-profiles` and inspect candidates with
`nes-multicart-inspect CARTRIDGE`. Use `nes-multicart-build GAME1 GAME2
--authored-compatible --output /private/new-multicart` only for authored
NROM games satisfying the declared mapper restrictions. The flag asserts
behavioral compatibility that a header cannot establish. The
[multicart contract and native checks](NES_MULTICART.md) describe the menu,
bank switching, input handoff and tested emulator reset behavior.

For a complete resource census and scene-element outline of a qualified DOS
AGI 2.917 resource directory:

```text
fdisbull agi-scenes /private/game --profile 2.917 --stage outline
fdisbull agi-scenes /private/game --profile 2.917 --stage resolve
```

The second stage adds conservative local value resolution. Use `--include-ir`
and `--include-text` for private source investigation. It retains every LOGIC
as low-level IR or an opaque source obligation; it is not an executable game
model. Read [AGI scene census](AGI_SCENE_CENSUS.md) and the bundled
`references/agi-scenes.md` before interpreting its coverage counts.

For the separately qualified KQ1 initial-audience bow:

```text
fdisbull kq1-bow-intents /private/kq1 --output /private/bow.package.json.gz
fdisbull kq1-bow-evaluate /private/bow.package.json.gz --state-file /private/before-bow.json
```

The second command executes named UIL rules and bound engine requests against
a declared state. It does not operate a guest or supply animation timing.
Follow [the interaction contract](KQ1_BOW_INTENT.md) for state qualification,
completion events and explicit modal acknowledgements, and read
[verification](VERIFICATION-KQ1-BOW-2026-10-30.md) for the distinction between
source comparisons and selected native observations. Unknown contexts return
`unrecovered`; the complete census remains low-level IR.

### Compare a source block with shared semantics

For the supported 0.23 DOS profile, read `udl-uil-udc.md` before using
`udl-lift-asm`, `udl-lift-c`, `udl-verify` or the `udc-*` commands. UDC currently
retains original x86-16 MZ/COM version-1 bytes; it does not generate general DOS
code or recover a whole game. A Z3 result covers only the explicit modeled
register boundary and assumptions. Read `docs/UDC_DOS.md`,
`docs/UDC_TESTING.md` and `docs/BOUNDED_PROOFS.md` for the supported schema and
limits.

## Keep results within their evidence

For one pure selected byte/word block, `build-web-block` emits guarded Wasm or
WGSL under the same module UIL. Read [Web UDC profiles](UDC_WEB.md) for target
names, host ABI and original-backed CivD qualification. Browser/GPU availability
and application state commits need separate checks.

`build-web-shell` adds an explicit typed record arena and orchestration plan over
two interchangeable selected blocks. Read [the browser shell](UDC_BROWSER_SHELL.md)
before binding async results to application state; computation readiness is not
a commit, and cancellation does not release a submitted GPU job early.

Static decode, authored scene geometry, diagnostic state edits, text
projections, bounded proofs and live ordinary input are different evidence
surfaces. Report which one supports each conclusion, with source/version and
context. Keep missing or unsupported behavior unknown. Keep game assets,
checkpoints and byte-retaining project databases private; export only the
requested authored scripts, selected evidence and receipts.

Before promising a capability mentioned in a proposal, check the
[PR requirements backlog](PR_BACKLOG.md) and the final source. Incorporated
documentation, authored tests and fresh native acceptance have different scope.

## Research a progression or recovery task

For a game recovery or normal-progress request, reuse the selected edition and
available prior source, manuals and guides. Their claims can immediately seed
candidate names, values, actions and probes; investigate edition differences when
they matter. Extend a small milestone checklist as findings arrive. A guide naming
a key and radio creates two useful positive questions, not an obligation to prove
there is no third item. Search for additional prior work when it helps the next
question, without delaying an already useful probe.
The bundled `references/recovery-research.md` describes the progression from
source bytes to supported UDL/UIL and the scope of a bounded proof.

## Retrieve a large response

The core defaults to a 64 KiB inline response. When a reply contains an
`fdisbull-output-ref-1` marker with `status: artifact_required`, the wire payload
is incomplete and the original JSON is stored privately. Read its execution
summary separately: the operation can have completed or remain unknown.

```text
fdisbull output-info ARTIFACT
fdisbull output-select ARTIFACT /result/state --max-bytes 8192
fdisbull output-read ARTIFACT --offset 0 --length 4096
fdisbull output-export ARTIFACT /private/new-response.json
```

`output-select` returns a value only when it fits in full; `output-read` returns
a bounded base64-encoded byte range. The pointer for a raw `il-run` response is
`/state`, whereas a wrapped `request` response uses `/result/state`. Export
requires a new private path outside Git. Retrieving an artifact never reruns the
operation or advances the guest; the archived response is not a fresh runtime
observation. `output_unavailable` means full output could not be retained (for example,
storage or serialization failed), and no artifact exists;
it does not imply rollback or permission to retry. Output references are
distinct from project debugger artifact IDs. The default store is the user data
`fdisbull/output-artifacts` directory; `FDISBULL_OUTPUT_ARTIFACT_DIR` selects a
private location outside Git. Artifacts are not automatically deleted.

## Optional recovered tooling in the 0.35 source candidate

The [recovered tooling integration](RECOVERED_TOOLS_035_INTEGRATION.md) records
bounded Windows route fuzzing, explicit DOS launch/RTLink tools, source-only Drive
backup/sync helpers, shutdown receipts and their historical origins. Discover the
installed candidate before relying on these additions. Source inclusion does not
install a Drive watcher or qualify a native backend. The route-fuzz and crash probes
launch owned native processes only when explicitly invoked; the source-only tests
do not launch a guest. Historical research reports and proposals retain their dates.
