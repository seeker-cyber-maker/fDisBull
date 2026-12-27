# Live text projection

A text projection is an immutable, hash-checked project record over one pinned
progressive workflow revision. It exposes only authored public context and
object descriptions. The original guest remains authoritative: each read
checks all declared scenes against a paused guest, and exactly one complete
match is required. Ambiguous, unknown, inconsistent-frame, drifted-resource and
failed checks yield `{"complete":false}` without investigator details.

Save with `project.debug_save_text_projection(name, definition, parent=None,
version=None)`. Subsequent revisions require the current parent ID. Read with
`project.debug_text_projection_info(name_or_revision, version=None)`; an active
handle pins its selected revision. Open a live backend with
`session.text_projection(name_or_revision, resource_root)`; it implements
`observe()` and `act(request)` as described in [TEXT_PLAYER.md](TEXT_PLAYER.md).
`serve_stream(backend, reader, writer)` serves one request and response per
JSON line on caller-owned streams. Callers exposing it over a transport must
authenticate clients. The text host below does so with a private per-run
password file. The independently distributed player does not import fDisBull.

The source definition has this shape (IDs, names and text below are synthetic):

```json
{"format":"fdisbull-text-projection-1", "workflow_revision":"PINNED_WORKFLOW_REVISION",
 "contexts":[{"id":"room", "title":"Room", "description":"A door is here.",
 "scene_revision":"PINNED_SCENE_REVISION", "partial":true,
 "objects":[{"id":"door", "label":"door", "aliases":["gate"],
 "description":"A wooden door.", "scene_object":"SCENE_OBJECT_ID", "inventory":false,
 "bindings":[{"verb":"open", "item":null, "action":"WORKFLOW_ACTION_NAME",
 "dispatch":{"kind":"scene"}}]}]}]}
```

`item` is null or the internal ID of another object in that context. Verbs are
lowercase. Objects and their verbs are exposed only while the scene's visibility
predicate is true; readiness and enabled predicates are checked separately at
act time. Context and object IDs on the wire are opaque, handle-scoped values,
not the authored internal IDs. The opaque token binds the projection, workflow,
run, runtime epoch/load, frame, state revision and recognition/availability
result. Repeated paused reads of the same state retain the same token. A token
from another handle cannot be used here. Clients must treat IDs and tokens as
opaque and refresh them after reconnecting.

Each binding pins a workflow action in the same scene. `scene` dispatch invokes
that action's scene object. `movement` dispatch uses `{"kind":"movement",
"args":{...}}`, with the keyword arguments accepted by `session.move`, including
`macro_set`, `start`, `stop`, `observations`, `until`, `progress` and `settle`.
`assisted-travel` uses `{"kind":"assisted-travel","plan":{...},
"timeout_ms":10000}` and requires a validated plan pinned to the same scene.
These descriptors are investigator-side data and are never returned in the
player view. Assisted travel may change guest memory and skips traversal as
specified by its plan; it is an intentional assistance profile, not ordinary
movement. The workflow checks resource identity, dependencies and the scene
again before dispatch, and stores its private receipts. The bridge compares the
token again under the workflow controller lock immediately before the callback.
Other controllers must honor that same lock; this interface cannot serialize
uncooperative external guest control.

## Private live checkpoints

The live backend supports `save(slot="live")` and `load(checkpoint="live")`;
the line protocol uses `{"op":"save","slot":"live"}` and
`{"op":"load","checkpoint":"live"}`. Save returns an opaque checkpoint ID
and advances the named slot while preserving older IDs. Load accepts either a
slot or a returned ID. An existing slot takes precedence if its name also looks
like an ID; prefix `id:` to select the opaque ID explicitly in that case.
A missing slot returns `missing`; an incompatible,
corrupt, interrupted or otherwise failed restore returns `incomplete` and
blocks projection handles on that session until a successful restore. It never silently starts a fresh
game after a failed restore. Public replies do not include private paths,
runtime addresses, native states, or debugger errors.

### DOSBox-X restore behavior

Checkpoint records, native experiment artifacts, binding recipes and private
diagnostics stay in the project database. Capture requires a paused, qualified
projection, verified runtime binding witnesses, and the native experiment
backend. It refuses untracked debugger controls; supported owned breakpoints,
watches and hooks are captured by the native experiment mechanism. Active code
layers remain outside the original-byte workflow qualification. On load, the
source and byte version, native backend, pinned projection and workflow, and
resource inventory must still match. Native state compatibility checks include
the mounted game files. Runtime bindings are invalidated and re-established
with their captured witnesses. Restoring rotates public tokens, so pending
actions and clarifications from an earlier state must be discarded.

Native restore invalidates its cached frame. The host therefore advances a
bounded guest interval after each restore, defaulting to 100 guest milliseconds
and configurable as `checkpoint_prepare_guest_ms` (1–10,000). The response
reports requested and measured guest time; game logic can run during this
interval. A breakpoint, watchpoint, hook, timeout or incomplete fresh scene
check makes restore incomplete; it is not automatically resumed. The setting
is distinct from the initial host `prepare_guest_ms`. These checkpoints preserve
the native state and owned controls; they do not establish full game fidelity.

A scene action reports success only after its observed outcome is complete and
matched; movement and assisted travel require their own complete, successful
result. Accepted input alone is not success. Errors and partial execution are
reported generically as incomplete; they may already have changed the guest.
Detailed private workflow receipts retain the actual result or error. Public
authored labels, aliases, prose and verb lists must themselves be suitable for
the player profile. This interface does not verify that descriptions match a
specific game's perceptual information, nor does it implement a full game or
prove text/graphics equivalence.

## Loopback host

`fdisbull.text_host.host(config, on_listen=callback)` starts the selected native
debugger, optionally restores a stored state artifact, binds the explicitly
listed runtime fields, and then serves one connection on IPv4 loopback. It
opens an existing project and uses `game_dir` as both the debugger game directory
and workflow resource root. No game, debugger, state or database is bundled.
For example:

```json
{"format":"fdisbull-text-host-1", "project":"/path/to/project.fdb",
 "backend":"/path/to/debugger", "game_dir":"/path/to/game",
 "version":1, "projection":"public-view", "state":"stored-state-artifact-id",
 "bindings":[{"name":"actor", "address":1234, "length":16,
              "expected_hex":"4142", "provenance":{"source":"qualified observation"}}],
 "port":0, "timeout_ms":60000, "prepare_guest_ms":100}
```

`version`, `state`, `bindings`, `port`, `timeout_ms`, and `prepare_guest_ms` are optional. Each
binding requires `name`, integer linear `address`, `length`, `expected_hex`,
and `provenance`; `mask_hex` is optional. The runtime validates the witness
against the paused guest. Addresses and witnesses must be supplied from the
user's qualified context; the host does not discover or guess them. A failed
restore or binding closes the session and project before opening a listener.

`prepare_guest_ms` defaults to 0. When explicitly set to 1–10,000, the host
advances that many guest milliseconds after restore and binding, before opening
the listener, to allow a fresh frame to be produced. This changes guest time and
may execute game logic; it is not a passive observation. The run uses fast
forward, stops on hooks, and has a host timeout capped at 30 seconds (or the
configured timeout, if shorter). A breakpoint, hook, timeout, or other stop
prevents listening; no automatic continuation occurs. The endpoint callback
includes the requested and measured guest duration and the stop outcome when
preparation succeeds. The workflow still performs its normal fresh checks;
preparation does not guarantee that the resulting frame matches a scene.

Port 0 selects an available port. The callback receives `host`, `port`, and
`password_file` on the owner thread. Connect the separate player with
`--connect 127.0.0.1:PORT --connect-password-file PASSWORD_FILE`. The host
creates the file in a private temporary directory and removes it on close.
The player sends the password before any observation or action. Invalid
connections close without consuming the one authenticated client slot.
The host accepts one authenticated client and closes the session and project on disconnect.
The default 60-second timeout applies separately to waiting for a client and to
each idle socket read; it can be set from 1 to 600,000 milliseconds. A client
that continues issuing requests can keep the connection open. It is not an
automation or a persistent service. Loopback restricts remote network access,
but other local processes may connect and delay admission. Protect the password
file and the endpoint callback output; TCP traffic is not encrypted.

## QEMU DOS process

Use `session.text_observe(projection, resource_root=root)` and
`session.text_act(projection, request, resource_root=root)` or their
`debug-text-observe` and `debug-text-act` JSON equivalents.

A version 1 projection needs a retained source frame. A verb can invoke a
single physical click if it has a resolved `scene` binding to a ready
pixel-backed scene-1 object and the observed CuteMouse cursor is already
on its point. The text view withholds unsupported verbs. To allow calibrated
motion, pass `position_cursor=True` to **both** text calls. In JSON place
`position_cursor` alongside `resource_root`, outside the player request.
Only execution can move the pointer. Tokens and target IDs from a view
with a different positioning choice are invalid. Use a fresh observation
after any separate pointer motion. The token includes the retained raster
identity, stopped clock and control revision.
Input dispatch consumes that generation even when a competing stop
interrupts the click.

For keyboard actions, use the example shape above with
`"format":"fdisbull-text-projection-2"`, an exact
[version 2 workflow](PROGRESSIVE_SCENES.md#native-qemu-dos-process),
scene-3 contexts and only `{"kind":"scene"}` dispatches. Each request uses
the same stopped virtual-clock machine. A context must match uniquely across
the declared RAM checks at the same capture epoch and clock position. No
screenshot or frame identity is inferred. Verbs with unresolved dependencies
are withheld. The opaque token binds the session, resource directory, policy,
projection and live observation. Submit the displayed object's opaque ID as
`target` with `verb`, `item` (null for no item) and `context_token`.

The workflow bounds and first-stop rules apply. Both routes use physical
input even under an assisted session policy. An incomplete reply can follow
partial delivery. Check the private workflow receipts before any further
input. For a separate Player with save and restore, see the two host profiles below.


## QEMU DOS text host for Player

A pinned projection for an original COM or MZ program can run
through `fdisbull text-host` and the standalone `fdisbull-player --live`.
The optional `qemu_dos` object selects this route. The `backend` field still
names the actual executable. Existing host configurations keep their
DOSBox-X behavior.

### Keyboard and memory observations

Start with an existing project and an exact projection revision. The
keyboard projection must use `fdisbull-text-projection-2`, a version 2 workflow and
version 3 runtime scenes with physical keyboard actions. The following
template shows a private configuration for a program whose authored scene
uses a binding named `prompt`. Replace the example paths, revision, offsets
and witness bytes with those for your own program.

```json
{
  "format": "fdisbull-text-host-1",
  "project": "/private/prompt.fdb",
  "game_dir": "/private/original",
  "backend": "/tools/qemu-system-x86_64",
  "qemu_dos": {
    "dos_boot_image": "/private/boot.img",
    "dos_mcopy": "/tools/mcopy",
    "dos_startup_batch": "FDAUTO.BAT",
    "qemu_firmware": "/tools/pc-bios",
    "qemu_checkpoint_tool": "/tools/qemu-img"
  },
  "projection": "REPLACE_WITH_REVISION_ID",
  "spatial_mode": "physical",
  "fair_play": true,
  "prepare_guest_ms": 500,
  "bindings": [
    {
      "name": "prompt",
      "space": "physical",
      "source_offset": 307,
      "length": 6,
      "expected_hex": "4f4b",
      "provenance": "Authored MZ prompt report"
    }
  ]
}
```

The host resolves each offset from the start of the loaded program module.
For an MZ file, exclude the header. A COM module starts at the first
program byte after the PSP. Every range must fit the verified live module.
The host checks the witness bytes after initial preparation and again
after every restore. Keep the host configuration, project and external
object store outside the game directory. Reopen with the same project and
object store. The game's resource inventory must still match.

1. Start `fdisbull text-host /private/host.json`. The host uses pipe
   transport, a virtual clock, a private DOS disk and physical fair play.
   An optional initial guest interval must finish at an ordinary timer stop.
   The first scene must be recognizable before the host opens its socket.
2. Use the returned port and password file to start the Player with
   `fdisbull-player --connect 127.0.0.1:PORT --connect-password-file PASSWORD_FILE --live`.
   Send one JSON object per line. For a projection offering a `press` verb
   on an object labeled `A`, a turn can be `{"commands":["press A"]}`.
3. End the Player input stream to disconnect. Start a new host using the
   same configuration and connect with the new endpoint. Player loads
   its `live` slot before the first turn. The prior host's object IDs and
   tokens expire. Observe again to get fresh actions.

To stage a game directory on the private IDE disk, add
`"dos_file_mode": "checkpointed"` inside `qemu_dos` and use a DOS boot
template compatible with hard disk startup. A batch file that switches to
drive A can prevent startup. The optional
`"qemu_disk_read_profile": "sync-pio"` requires the matching IDE-capable
producer. Restore checks the original runtime and disk mode. Files stay
inside the saved guest workspace. Live host directory refresh is unsupported.

### Positioned clicks in one screen scene

For a stable mode 13h screen in an original DOS program, the Player can
send one physical mouse click for a named verb. The guest must already
have its pointer over the target. The Player sends no cursor motion.

Use the launch configuration above with these changes.

- Set `projection` to an exact `fdisbull-text-projection-1` revision.
  Its version 1 workflow and all contexts must use a single 320 by 200
  pixel scene. Each action must name a click in that scene.
- Omit `bindings`. Use physical fair play. In `qemu_dos`, set
  `"qemu_retrace": "precise"` and supply the admitted FAT12 floppy with
  CuteMouse 2.1b4, the matching QEMU build, firmware and checkpoint tool.
- Set `prepare_guest_ms` to a positive interval up to 10,000 ms. This is
  the initial wait for the program to reach graphics mode. On fresh
  launch, the host then captures one complete source frame. The endpoint
  includes this extra time in `guest_elapsed_ns` and reports it separately
  as `frame_elapsed_ns`.

The opening frame must match every RGB pixel of the authored QEMU
reference. Use a stationary screen without a blinking cursor or visible
timer. The host checks the reference and establishes a new frame identity
on each owner. A previous run's reference cannot authorize a direct
debugger click. The saved game can have different pixels after a move.
On load the Player verifies the saved pixels, button counters, driver
state and clock before offering a new observation. Read the new object
IDs and token after every reconnect.

The [authored door test](../tests/test_qemu_text_host_mouse_native.py)
uses `{"commands":["open Door"]}`. The guest changes the door pixel
only after it sees both button edges. Reopening the changed scene cannot
replay the click. If a breakpoint interrupts a press, the previous
save remains available. Reconnect to that save before continuing play.

### Save and recovery

The two backends have independent slot names. A native checkpoint refers
to a verified process or workspace archive and pins the source, workflow,
launch profile and binding recipes. Reopening replaces the machine owner,
resolves the physical bindings or retained frame afresh and verifies
the saved content, input evidence and virtual clock. Restore spends no additional guest time.
Omit `state` and `checkpoint_prepare_guest_ms` on the QEMU route.

An interrupted action can already have delivered input. The channel blocks
further actions and automatic saves until a successful restore. A failed
restore also leaves the channel unavailable. Inspect the private project
receipts before recovering. Reconnect to the previous known-good slot or
load an explicit checkpoint ID. If no save exists, close the host and
restart from the original program.

Changed turns store full machine states. Each state is limited to 128 MiB
and all runtime artifacts in one project share a 256 MiB limit. When a
turn saves immediately after a matching restore with no guest action or
state change, it can reuse the verified archive under a new checkpoint ID.
Older saves remain available. A failed save leaves the previous slot intact.
The standalone host excludes cursor positioning, movement, assisted
travel, arbitrary debugger controls and direct addresses.
