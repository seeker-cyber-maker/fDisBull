# DOS screenshot hooks on QEMU

## Explicit source raster advance

An ordinary screenshot leaves guest execution stopped. To see a new scanout
after a layer change, explicitly select a QEMU build with native source
stepping, a virtual clock and precise retrace. Start an observing VGA stream
in the current graphics mode. Inspect the live session before requesting
execution.

```python
caps = debug.call("agent.capabilities")["native_capabilities"]
profile = caps.get("screenshot_source_advance")
if not profile:
    raise RuntimeError("No native source advance on this run")
debug.video_frame_start()
debug.screenshot_hooks({
    "require_fresh_frame": False,
    "suspend_layers": [layer_id],
    "post": [{"op": "registers"}],
})
image = debug.screenshot("unmasked.png", advance_source_frames=3)
proof = image["screenshot_hooks"]["source_preparation"]
assert image["metadata"]["frame_identity"] == proof["completed"][-1]["frame_identity"]
```

`advance_source_frames` belongs to this single `screenshot` call. The same
literal integer is supported by `debug-screenshot` and the `screenshot` step in
an explicit `qemu-dos` script. It works with or without a stored passive hook
policy. The policy itself cannot cause execution. The ordinary macro and
comparison-trial screenshot routes refuse advancement. The retained read
`video.screenshot` does not advance the source.

Request 2 through 128 rasters with hooks enabled. An initial raster may have
rows from before preparation. The selected raster must start and sample
after the stopped pre-hook boundary. Each advance requires the next frame
number on the same owned stream and an actual frame stop. The PNG retains
the selected frame identity, state revision, sample times and RGB hash.
Each completed preparation step also records its `raster_mode` with profile,
mode identifier, width, height and any explicit scanout layout. A change
during preparation or a disagreement with the final PNG metadata stops
publication. A late publication failure closes the uncertain owner. Check
the restore result before using the original layer stack again.
The grid is derived from that PNG. A new raster can still depict a partly
drawn game screen. Game completion, CPU/image atomicity and DOSBox-X phase
equivalence remain unknown.

Preparation advances guest time and may change CPU, devices and memory.
Only the original layer order is restored. Release pending physical input
and resolve any schedule first. An earlier stop, changed owner, expired
deadline or stale raster prevents a successful capture. Inspect the
`ScreenshotHookError` result for the first error, completed prefix,
interrupted stop, published image and cleanup outcome. Read a retained
oversize JSON reply by artifact ID without replaying the command.

### Recover a failed JSON capture

Inspect `error.result` on a failed `debug-screenshot` reply. A stop
during preparation leaves `capture` null. If the postcondition fails
after a successful PNG write, `capture.artifact` identifies the image
already in the project. Check `restore` before using the original layer
stack. An oversized reply can be exported through its output artifact.
Requesting another screenshot would start another attempt.

If the native journal write is late or unconfirmed, a
`screenshot-hooks-terminal` event for the same run and attempt supersedes
the original `screenshot-hooks` outcome. It records the failure without
running any phase again. If that event also fails, the caller receives
`terminal.publication_error`. The saved journal alone may then be
incomplete.

## Passive configuration

Native `qemu-dos` sessions can prepare a **stopped QEMU display surface** using
the shared version-bound screenshot-hook policy. Each policy must explicitly
set `require_fresh_frame: false`. The adapter accepts `assert`, `memory`, `code`,
`registers`, `status`, `layer-stack`, and `layer-enable` in the pre/post phases.
The stored phases reject `run`, `wait`, input, frame advancement and the
legacy freshness requirement before effects. The explicit source option
above is a separate capture request.

```python
debug.screenshot_hooks({
    "require_fresh_frame": False,
    "suspend_layers": [layer_id],
    "pre": [
        {"op": "memory", "address": runtime_address, "length": 2, "as": "value"},
        {"op": "assert", "value": "$value.hex", "equals": "3412"},
    ],
    "post": [{"op": "registers"}],
    "timeout_ms": 10000,
})
image = debug.screenshot("stopped-surface.png")
```

The persisted policy uses the common DOS grammar. QEMU validates it again
against its native method signatures and semantics. Memory addresses are
literal machine addresses with the native default physical address space;
legacy `cs` memory parameters are refused. Primitive parameters and all layer
destinations must be literal; assertions can reference earlier phase results.
The plan is limited to 256 referenced layer patches and 64 KiB of total layer
bytes and 256 distinct possible cleanup stacks, in addition to the existing
64-layer stack and 100-step phase limits.

Capture validates policies written directly through `Project` as well as
policies written by the native session. Whole-script admission follows known
literal `screenshot-hooks` setters in order, so a later screenshot uses the
prospective policy. Runtime admission rechecks the actual stored policy.

The adapter holds one unchanged machine owner/lock and one inherited host
deadline through admission, pre, capture, post, and restoration. It pins the
project/run, immutable version, process/checkpoint epochs, task binding, and
the exact original layer order and definitions. Every layer control uses the
existing native expected-byte and receipt guards; existing source, history,
selected CPU undo, and voluntary fair-play policy retain their usual meaning.
Post destinations are checked for every possible failed pre-prefix before the
first transition. A changed owner, layer hash, deadline, or uncertain restore
cannot trigger a replay or a cleanup continue. Unresolved modified controls
quarantine/close the owned machine. A refused preflight preserves entry input
ownership. Failed reports preserve the executed prefix, first error, any
published capture, and separate post/restore/close errors.

The passive surface adds only a nested `metadata.screenshot_hooks` object. Its
original capture ID, CPU and clock bracket remain authoritative, and both
`completed_guest_frame` and `guest_frame_id` remain `null`. Layer suspension
does not imply the guest has redrawn VRAM. Grid output derives from the saved
surface and carries that same bounded provenance. `capture_surface()` remains
a direct passive observation; `screenshot(hooks=False)` explicitly bypasses
the configured workflow.

## A game update before the next draw

The `screenshot-game-paired` selection starts the original Snake MZ
program and submits one physical N. On entry to `RENDER_FRAME` the
application has moved its head from cell 308 to 309. The game still
reports one completed draw and the VGA playfield still shows cell 308.
The test checks these independently.

During the redraw, BIOS text output changes the VGA configuration on
the selected QEMU build. The old stream stops with
`configuration-changed`. The hook publishes no PNG. Its register
observation must match the original stop. The test explicitly runs to
the next keyboard poll and opens a different stream. With no second N,
the guest reports one key and two draws. The test then requests twelve
rasters. DOSBox-X uses its own timed pre-hook and freshness check.

The PNG and the stopped VGA bytes must both agree with all 38,400
playfield pixels computed from the program's cell geometry. The tested
DOSBox-X driver also draws a pointer. Its reported coordinates and full
16-row mask must match over a blank part of the board before comparison.
The paired result excludes the HUD and any assertion of equal full-screen
RGB or redraw timing. Both sessions must exit normally and their stored
PNGs must reopen with the same pixel hashes.

The separate `screenshot-game-native` selection checks QEMU without a
legacy runtime. It uses the same game and application observations.

## Verification

`tests/test_qemu_screenshot_hooks.py` exercises real project, policy, script,
and artifact persistence over an explicit stopped boundary peer, including
preflight, prospective setters, failures, deadlines, replacement owners,
immutable definitions, caller input preservation, and provenance isolation.
`tests/test_qemu_screenshot_hooks_native.py` is an optional authored COM
witness using the explicit `FDISBULL_QEMU_CLOCK` runtime lane. It checks actual
native layer suspension/restoration, unchanged CPU/virtual time, no GDB
execution during hooks, first assertion stop, and preserved pending input.
Its collection without a selected runtime is not native qualification.

`tests/test_qemu_screenshot_source.py` uses host peers to exercise stream,
time, input, cleanup and artifact guards. The native paired check in
`tests/test_qemu_screenshot_source_native.py` runs the same authored COM
under both emulators. Mode 13h redraws the full 320 by 200 screen. The
`vga-640x480` profile adds planar Mode 12h and banked VBE 101h. The guest
uses all four planes or five bank windows to paint a pattern, then changes
one palette entry as the layer is suspended and restored. The tests decode
each PNG and compare every pixel against the expected pattern, including
the unchanged colors. They also compare both emulators, verify project
reopen and check that an earlier QEMU breakpoint interrupts capture without
publishing an image. DOSBox-X uses a bounded guest-time pre-hook. QEMU uses
three explicit raster advances. The comparison covers visible output and
cleanup, without assuming synchronized rendering.

The independent FreeDOS case in `tests/test_qemu_screenshot_cold_native.py`
uses two JSON servers and no DOSBox selector. An authored COM opens a
four-byte file, reads `AB` and repaints the screen. At the checkpoint,
a RAM layer masks the color or palette entry, Shift is held and a later
breakpoint is armed.
The first server continues and exits. The second server reopens the project
without the original directory and restores the saved generation. It compares
registers, virtual time, the retained masked image and key ownership before
running. The next capture must show the same red pixels, time and frame number
as in the first process. Both runs must reach the saved stop with `ABCD`
and one uppercase A, then release the keys and exit 37. The test reads
large screenshot responses back by artifact ID and verifies the PNGs offline.
The three authored layouts run on the selected FreeDOS profile. Other
drivers, user interfaces, external tools and general restore equivalence
need separate evidence.
