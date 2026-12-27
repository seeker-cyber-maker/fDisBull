# Native DOS scene navigation and positioned clicks

These two Python and JSON operations use the selected COM/MZ process and the
explicit virtual/precise source-raster profile. DOSBox remains the default.
They require a saved `fdisbull-scene-1` with a reference captured by
`capture_video_frame` in this run, stream, mode and restore epoch. The match
must sample pixels. This profile accepts pixel and constant predicates,
including logical combinations, and refuses memory expressions. Reauthor the
reference after a new stream, mode change, checkpoint restore or cold launch.

## Check a footprint

Call `debug-scene-navigation` with `run`, `scene`, `point` and optional
`footprint`. The point and actor rectangle use the manifest's named game
space. The implementation reevaluates scene identity, colliding scenes,
modal handlers and collider predicates on a stopped retained raster. A
mismatched, blocked or ambiguous scene gives `unknown`. An unavailable
owner or invalid manifest refuses the request. `clear` describes the
declared mask at this observation only. It neither moves the actor nor
establishes a path or maps that point to a mouse coordinate.

## Send one physical click

`debug-scene-click` requires `run` and the same arguments as this Python
example. Select the current frame after positioning the cursor independently,
or explicitly opt in to relative motion as described below. Neither route
teleports the cursor, writes guest RAM directly, changes policy, retries
an input or releases a button after a competing stop. A popup blocks the
click by default.

```python
frame = debug.frame_probe([])
result = debug.scene_click(
    scene=revision, object="door", delivery="observed-int33",
    session_id=frame["session_id"], mode_id=frame["mode_id"],
    frame_id=frame["frame_id"], timeout_ms=5000, slice_ms=20, compact=True)
```

The capability indicates available machinery. Live admission also requires
the pinned CuteMouse 2.1b4 on an unchanged FAT12 boot image, a stopped
real-mode 320×200 guest, neutral input, and an observed cursor at the
authored interior point. Only left and right clicks are supported. The scene,
visibility, readiness and enabled predicates must match without conflict.
An already-true outcome refuses input. The action records the precondition
observation before issuing the press.

The host deadline includes admission, optional motion, all three button phases, destination
polling and storage. The object's virtual budget must allow two 50 ms
edge windows and the declared minimum hold (80 ms by default). The remaining
budget covers up to 1,000 postcondition samples. A successful result requires
both observed driver edges and a matching declared predicate on a newer
retained frame. The original room can disappear. A newer frame alone does
not establish complete application drawing or causation.

## Opt in to physical positioning

Pass `position_cursor=True` in Python or `"position_cursor": true` in the
JSON parameters. Keep `delivery="observed-int33"` and the exact initial
session, mode and frame identifiers. Omitting the flag still requires the
cursor to be on the target before dispatch. The point comes from the
selected object's 320×200 source raster. The verified Mode 13h driver
reports two horizontal units per pixel and one vertical unit per row.
Navigation coordinates never enter this calculation.

Each relative packet carries up to four counts per axis. Motion requires
the calibrated ratio, sensitivity and rounding state. A plan exceeding
32 packets or the object's virtual budget refuses before movement. Allow
50 ms of virtual time per packet in addition to the button phases. A
measured overrun can consume the remaining allowance and prevent the press.

After every packet the operation checks QMP sequence acceptance, elapsed
virtual time, the pinned driver's raw and visible positions, button state
and edge counters. It then rechecks the named object and its precondition
on a newer retained raster from the same stream. A changed or ambiguous
scene, already-matched outcome, missing fresh frame, incorrect landing,
or unexpected stop ends the attempt before a press. The final click
revalidates the actual stopped cursor against that landing frame. A
successful destination predicate requires a frame newer than the landing.

The `positioning` receipt records the planned and attempted packets,
measured positions and any verified landing. `input` refers to the button
operation only. A null `input` after motion does not mean the cursor stayed
still. Hover can change the application before any button press. The
guest's internal interpretation remains unknown without separate evidence.

## Dismiss one declared popup before the target

A scene can declare up to 16 alternative popup controls. Each needs a
distinct name and click point, a pixel guard in `when` and a pixel
postcondition in `outcome`. Every point must be outside all named object
masks. The click planner validates every declaration, including inactive
controls, before moving.

Only one guard may match the selected frame. The planner checks that
handler's postcondition on the same frame, then checks its identity again
during positioning. Two matches, a changed control, a stale frame or an
unsupported declaration stop the action. Declaration order never breaks
a tie. With no matching guard, a ready object can be clicked directly.

```python
frame = debug.frame_probe([])
result = debug.scene_click(
    scene=revision, object="door", delivery="observed-int33",
    session_id=frame["session_id"], mode_id=frame["mode_id"],
    frame_id=frame["frame_id"], position_cursor=True, handle_popups=True,
)
if result.get("popup"):
    dismissal = project.debug_scene_observation(result["popup"]["observation"])
```

Both clicks share one host deadline, the object's guest time and a total
limit of 32 motion packets. The first check budgets both journeys before
moving. Each motion must leave its own destination valid. The handler
must disappear and its postcondition must match on a newer frame. The
second click requires fresh target readiness, an unmet object outcome
and continuous driver and clock observations. A change ends the action.
An absent popup takes the ordinary single-click path.

When the handler runs, `popup` links its own observation and reports its
status and elapsed time. `target_observation` identifies the separate object
receipt if one was stored. The outer duration includes both phases. A stop
during the first phase leaves `input` null for the object. Inspect the
popup observation and `next_action` before sending any input. This route
requires full evidence. It never attempts a second dismissal.

The optional `tests/test_qemu_scene_popup_native.py` checks both releases
inside the same authored DOS program. Each button pair must land at the
expected guest coordinates before the program updates its pixel. The
DOSBox-X reference uses its own absolute input interface. The QEMU
direct and saved-script routes use observed relative motion. A fourth
case stops at the first dismissal and requires exactly one pair of edges.

## Recover from interruption

On failure inspect the `SceneError.result` receipt, including `input`,
`stop`, `next_action` and `before_observation`. A press can leave an owned
button lease. Resolve that lease explicitly according to the actual stop.
An uncertain transport or publication failure after dispatch quarantines
the original owner. Never replay a click merely to retrieve evidence.
`debug-scene-observation` retrieves stored observations by ID. They describe
historical facts and confer no live authority.

The paired two-control check in `tests/test_qemu_scene_popup_native.py`
uses the guest's own button log. It verifies each alternative and rejects
two matches with zero guest edges. In the QEMU recovery case the guest
has consumed both dismissal edges when a user breakpoint interrupts the
operation. After confirming neutral input, the caller advances to a new
display and explicitly requests the target alone with `handle_popups=False`.
The earlier stop remains recorded. The old frame is refused.

The host tests use an authored peer. The optional native tests in
`tests/test_qemu_scene_interaction_native.py` exercise an authored DOS
program that changes a pixel only after polling both button states. The
second case interrupts at the guest's press branch and checks the outstanding
lease. The existing private clock, DOS disk and CuteMouse fixtures are
required. These tests do not qualify other drivers, games or timing parity.

The additional `tests/test_qemu_scene_position_native.py` witness independently
records the guest's INT33 AX=3 positions and press/release count in its own
RAM. It checks a six-packet move followed by a click and two cases where
the guest sees motion without a button press. One interrupts on a motion
breakpoint and the other changes the scene while the cursor moves.
