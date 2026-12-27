# Native DOS workflow gates

These Python and JSON methods apply to an owned, stopped QEMU DOS process.
Choose the virtual clock profile. Inspect the session capabilities and use
the source/version that owns each persisted revision. A stored observation
can explain a previous result. Every invocation needs fresh guest evidence.

| Operation | Required input and bounded result |
| --- | --- |
| `debug-scene-navigation` | Pixel-backed scene-1, active retained raster and game-space footprint. Returns a classification without advancing the guest. |
| `debug-scene-click` | A scene-1 object with the current retained `session_id`, `mode_id`, `frame_id` and `delivery=observed-int33`. By default the CuteMouse cursor must already be at the point. Set `position_cursor=true` to request bounded motion and fresh scene checks. Requires press and release observations and a later raster matching the outcome. |
| `debug-spatial-action` | Physical policy, a pinned map whose source context is the exact scene-3 revision, and a `fdisbull-spatial-action-1` definition. Its ID selects the scene object. Its single input must match the stored press including modifiers and durations. |
| `debug-assisted-travel` | Assisted policy and a `fdisbull-assisted-travel-1` plan with exactly one value edit in the same room. Results distinguish verified writes, guest progress, competing stops and observed outcome. |
| `debug-workflow-observe` and `debug-text-observe` | Version 1 uses retained-frame recognition. Version 2 uses scene-3 RAM predicates. Text views expose opaque tokens, labels and available verbs. |
| `debug-workflow-act` and `debug-text-act` | One physical action under the pinned inventory, readiness, ownership and deadline checks. Version 1 supports one scene-1 mouse click, with explicit opt-in for positioning. Version 2 supports one named keyboard press. |

## Positioned workflow clicks

Check `scene_click` on the process, then call `workflow_observe` with the
specific action. Look for `input_profile="scene-1-positioned-click"`. The
driver must report released buttons and the exact selected point on an
owned Mode 13h source raster. The outcome must still be false. Both the public text route
and the private workflow route recheck the resource inventory and the
stopped raster before the press. A completed result requires observed press
and release edges at the target and a later raster matching the outcome.
A later matching pixel cannot prove causality for an arbitrary guest.

By default the pointer must already be on target. To allow physical motion,
pass `position_cursor=True` to the observation and action calls. The
workflow reports `scene-1-motion-click` for an eligible target. The text
player binds the option to its observation, so both calls must agree.

```python
selection = dict(resource_root=root, position_cursor=True)
view = session.text_observe(projection, **selection)
if view["complete"]:
    doors = [o for o in view["objects"] if o["label"] == "Door" and "open" in o["verbs"]]
    if len(doors) == 1:
        request = dict(target=doors[0]["id"], verb="open", context_token=view["context"]["token"])
        response = session.text_act(projection, request, **selection)
```

Observation checks the path without moving the cursor. Execution sends
at most 32 calibrated packets within the scene's time limits. Each packet
needs a new raster, a confirmed driver position and a fresh resource check.
A changed scene or a competing stop ends the attempt. Workflow clicks
never dismiss popups.

The [authored door fixture](../tests/test_qemu_scene_interaction_native.py)
changes its test pixel only after observing both edges. Its interrupted
variant stops on the press and checks that the private receipt still
identifies the outstanding release. The text player receives a generic
incomplete result.

### An interrupted click in Snake

The [original Snake comparison](../tests/test_qemu_snake_mouse_native.py)
compares caller-controlled positioning with the opt-in motion route. Each
trial moves to STEP and submits one public text verb.
Reconfiguring the display can retire the source stream while the button
is down. The text action returns incomplete. Its private receipt identifies
the press and the held lease. The caller releases that lease once, starts
a new stream and observes the new board. Do not click again to recover a
missing observation.

The test compares the head and body cells, game tick, button state and
VGA memory with the same original program under DOSBox-X. A matching later
board leaves the interrupted workflow receipt unchanged.

## Workflow polling

For a scene-3 keyboard object whose result persists until another input, a
larger polling interval can reduce host work. Set the interval on the object
before saving the scene revision and binding it to a workflow. For example,
use `obj["workflow_slice_ms"] = 100` for a board that waits for the next move.
Omitting the field keeps the existing 10 ms interval. It belongs to the
private scene definition. Text command payloads cannot override the interval.

Both workflow and text routes use this value, including saved scripts. The
first measured clock request includes the scheduled key edges and one poll
tail. Subsequent requests use at most the remaining guest allowance. Larger
intervals may miss a transient effect or observe a later guest state. Keep a
short interval when the observation window matters. The original host and
guest deadlines, first-stop behavior, single input and stale-token refusal
still apply. The private action receipt records the requested interval in
`action_wait.input_plan.requested_slice_ns`.

The `real-game-qemu-only` set runs the ATTT checkpoint round twice, once
with the original scene declaration and once with a 100 ms interval. Each
case compares a full uninterrupted round with a round restored after move
two. Both must match the expected board after each key, reject obsolete
tokens, display the win, reset and exit. The interval does not certify a
general timing equivalence between games or engines.

## Spatial constraints and failure recovery

Use `debug-spatial-policy` to choose the mode. A fair-play latch keeps the
session physical across restore. For a physical action, bind room, X and Y
to typed runtime memory. Provide fresh predicates for map conditions.
The actor footprint must be clear before and after the press. The room,
nonspatial predicates, proximity before dispatch, declared outcome and
optional stationary endpoint check are independent requirements.

For assisted placement all observed fields must use one witnessed binding
and unsigned little-endian types. The edited field must appear in the
destination predicate. It cannot overlap the binding witness, room, context
or another observed field. Both declared scenes must be the same pinned
revision. The adapter checks expected bytes, uses the native guarded writer,
then requires at least one measured guest interval and fresh scene, room and
destination evidence. Polling is bounded by the plan, host deadline, 128
intervals and an 8 MiB evidence budget. A successful outcome establishes
the witnessed RAM state after guest execution. The caller still needs
independent evidence for animation, collision or engine adoption.

Inspect partial writes and the first competing stop before deciding how to
continue. A write may have taken effect even if the following observation
fails. No automatic rollback, backend substitution or action retry occurs.
For a stopped click, inspect the recorded lease and `next_action` in the JSON
error result. The [click contract](QEMU_SCENE_INTERACTION.md) explains recovery.
The [workflow](PROGRESSIVE_SCENES.md) retains private receipts while
[public text](TEXT_PROJECTION.md) reports a bounded result. After checkpoint
replacement, re-establish live bindings and obtain a new context token.

[Saved scripts](QEMU_SCENE_SCRIPTS.md) support all eight routes with literal
revision checks, bounded aliases and terminal stop handling. Macros retain
their prior operation set. The click route can dismiss one declared pixel
popup with explicit consent. More complex dialogs, multi-field placement,
portal transitions and story guards remain open. The host spatial policy
remains voluntary.

The [saved game script](../tests/test_qemu_scene_script_game_native.py)
reopens a stored projection, verifies a stale rejection, observes the board
after each move, then allows a separate input-free guest interval for the
win message. It reopens the project again to verify five action receipts.
A board update alone does not establish that the drawing has finished.

## Reproduction

Use the `workflow-adapters-host` and `workflow-adapters-native` selections in
[the work plan](DOS_QEMU_PARITY_WORK.json). Set the DOS and clock selectors
to the same executable and supply the pinned boot disk, firmware, mcopy,
NASM, CuteMouse, checkpoint tool and DOSBox-X reference. Missing inputs or
skips leave the corresponding gate open. No private runtime is shipped here.

The [paired text test](../tests/test_qemu_text_game_native.py) uses the
existing hash-checked ATTT fixture and a deliberately partial five-move
projection. It compares each board, player, winner, starter, win counters
and turn count to a physical DOSBox-X round. After four moves it closes the
FDB and QEMU, reopens the saved state in another owner, verifies that a
missing binding blocks observation, then rebinds. An old command must fail
without advancing the clock. A newly observed command wins. Five pairs of
workflow receipts account for five projected physical actions. Independent
keyboard controls then check the reset and normal guest exit on both engines.

The [separate complete-round tests](../tests/test_qemu_dos_game_parity_native.py)
retain the strict callback checkpoint comparison. The QEMU half can run
independently when DOSBox-X fails first. In the December 11 comparison,
DOSBox-X remained at mode 3 with 80 columns up to and including the immediate
restore, then switched to mode 0 with 40 columns at the winning key sample.
QEMU retained 80 columns through replay and reset. The guest-instruction
checkpoint before the blocking DOS read succeeded on both backends. These
are distinct observations. No general display, timing or campaign parity
follows from the five-move game.
