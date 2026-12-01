# SCUMM v2 room lifecycle and script scheduling contract

This note pins the next native implementation boundary for the isolated Amiga v2 processor. It is based on ScummVM v2.9.0 at commit `38af1883a2eb7a622c31bfc3708888bbcc47db48`. It is a behavioral map, not an implementation or claim of equivalence.

## Important correction: room script resources are not local offsets

In the old-bundle v2 room layout, the bytes at header offsets 22 and 23 are counts of room-associated sound and script resources. Their IDs follow the two object offset arrays at byte 28. `setupRoomSubBlocks()` calls `loadResource(rtSound, id)` and `loadResource(rtScript, id)` for those lists.

They are not the `_localScriptOffsets` table. That table is populated from `LSCR`/`LSC2` blocks in other room layouts. The room catalog therefore calls these `sound_resource_ids` and `script_resource_ids`; it does not label them local script offsets. `EXCD` and `ENCD` are separate inline room-script bodies.

## Room transition ordering

The reference `startScene(room, actor, object)` has a meaningful order. For v2, the relevant phases are:

1. **Stop transient presentation.** Stop talk, fade out the old scene, select the next transition effect.
2. **Detach the active room/local execution context.** If the current script belongs to a room object, floater object, or local room script, release its script-owned arrays and clear the current-script marker.
3. **Publish the requested room variable.** Set `VAR_NEW_ROOM` when the game defines it.
4. **Run exit behavior.** `runExitScript()` invokes the configured first exit global script, then the inline `EXCD` body in a room-owned synthetic script slot, then the configured second exit global script.
5. **Retire room-owned scripts and resources.** `killScriptsAndResources()` kills room, floater-object and local script slots and releases their script-owned arrays. Global script slots are not indiscriminately killed.
6. **Clear transient room presentation state.** Clear draw queues and room variables, clear room-owned arrays, reset sentence state for v1/v2, hide non-ego actors, and reset room palette state.
7. **Select and admit the new room.** Set current room and mapped room-resource identity, ensure the room resource is loaded, and clear the old room-object inventory. Room zero has an explicit early-return path.
8. **Build static room structures.** `setupRoomSubBlocks()` reads dimensions, room image data, `EXCD`/`ENCD` offsets and layout-specific script offsets. `resetRoomSubBlocks()` applies initial dynamic room subblocks such as walkbox flags. Initialize background buffers and instantiate/reset room objects.
9. **Initialize camera bounds and defaults.** Apply room dimensions and version-specific camera defaults.
10. **Apply version-specific actor placement and visibility.** `startScene()` has a special object-based placement path for later versions; v2 ego placement is handled by `o2_loadRoomWithEgo()` around the call to `startScene()`.
11. **Run entry behavior.** `runEntryScript()` invokes the configured first entry global script, then inline `ENCD` in a room-owned synthetic script slot, then the configured second entry global script.
12. **Run the v1/v2 startup script.** `startScene()` invokes global script 5 after the entry script. `o2_loadRoomWithEgo()` has an additional script-5 invocation after its own ego placement, camera and optional initial-walk work. Preserve both call sites until target traces establish the exact game-specific sequence; do not collapse them as a presumed duplicate.

This order is not one atomic resource read. Exit scripts can change state before cleanup; entry scripts run after room structures are initialized. The native model should expose phase boundaries and stop cleanly at a missing dependency or unsupported effect rather than silently advancing the room ID.

## v2 `loadRoomWithEgo` and movement ordering

`o2_loadRoomWithEgo()` resolves the object and room operands, obtains the ego actor, assigns the actor to the destination room using profile-specific placement state, then reads encoded coordinates and calls `startScene(actor_room, actor, object)`. The exact pre-entry coordinate rule is target-specific and is not asserted by this generic design note.

After `startScene()` returns, it resolves the entry object's XY/facing, adjusts that point to an eligible box, places ego in the current room, sets facing, positions/follows the camera, marks redraw, and resets sentence state. If both encoded X and Y are nonnegative, it requests a walk to that point. It then invokes script 5 again.

`o5_loadRoom()` (the handler used by the v2 `0x72` opcode table) resolves the room and calls `startScene(room, nullptr, 0)`; it does not itself place ego at an entry object.

`o2_walkActorTo()` only calls `Actor::startWalkActor(x,y,-1)`. It requests motion. It does not advance the actor to the destination in the opcode handler. `o2_waitForActor()` checks the actor's moving flag; while motion is pending it rewinds the script pointer over its operand and calls the break/yield path so the same instruction is retried later.

## Script-slot lifecycle

The reference `runScript()` behavior is materially different from the current one-active-script pilot:

- Script zero is a no-op.
- A nonrecursive start stops the existing script of the same number first.
- Global scripts obtain their code from the global script resource table and use `WIO_GLOBAL` ownership.
- Local scripts use a room-populated `_localScriptOffsets` entry and `WIO_LOCAL` ownership; a missing local offset is an error.
- A free slot is allocated, then number, code offset, running status, owner class, freeze resistance, recursion, freeze count, delay count, cycle and locals are initialized.
- `runScriptNested()` saves the parent script context, makes the new slot current, and immediately executes it. The parent resumes only if its slot/identity remains live and unfrozen.

`executeScript()` runs the current script continuously until an opcode clears the current-script marker through stop, yield, wait, or another control transfer. This is why `startScript` is not equivalent to enqueueing an event and why nested execution needs its own explicit bounded stack.

`runAllScripts()` first resets `didexec` on every slot. For v2 the scheduler has one cycle. It then walks script slots in ascending slot order and executes each live script in that cycle. `executeScript()` sets `didexec` only for versions above 2, so v2 must not inherit the later-version per-frame suppression rule. Newly started scripts can execute immediately through `runScriptNested()` before the scheduler continues its slot walk.

`stopScript()` kills global/local script slots and matching nested-script records. `stopObjectScript()` kills room, inventory and floater-object script slots. `killScriptsAndResources()` has a different room-transition scope: room/floater/local slots are retired while global scripts remain available. These owner classes must remain distinct.

## Native state model proposed for the next implementation

Keep the existing scalar/verb processor and its instruction-retirement journal. Add separate explicit structures rather than packing scheduler state into variables or overloading the trace:

- **Script slot:** stable slot ID, script number, owner class (`global`, `local`, `room`, `floater`, `inventory`), source resource ID, code offset/extent, PC, running/waiting/dead status, freeze count, delay count, cycle/priority, recursive/freeze-resistant flags, and locals.
- **Nested call frame:** parent slot ID plus parent PC/source identity and child slot ID. A bounded stack must reject overflow before mutation.
- **Room context:** requested room, current room, mapped resource ID, resource-bank binding, room dimensions, object directory, room-associated sound/script IDs, inline EXCD/ENCD spans, initial/live walkbox flags, and the phase currently being processed.
- **Object context:** object ID, directory index, OBCD/OBIM source spans, room/inventory/floater ownership, state/class/owner and script entrypoints. Image decoding and drawing remain separate capabilities.
- **Transition context:** source room, destination room, entry object, encoded entry coordinates, exit/entry script phases, cleanup cursor, resource admission state, actor placement state and failure reason.
- **Motion context:** actor room, current walkbox, requested destination, selected box route/legs, active leg, direction/facing, step accumulator and explicit tick owner. A host path proposal does not populate live movement state.

A room transition should be resumable at a named phase. A phase that requires unsupported execution must remain pending/blocked with the exact source and state preserved. Do not acknowledge `load_room` or `walk_actor_to` by simply advancing PC and pretending their effects occurred.

## Observation contract

The existing `events-2` journal records retired instructions and committed changes, with nonempty instruction bytes and retirement counters. Native movement advances outside the script opcode's one-time retirement. Future actor ticks need a separate typed motion observation or a deliberately versioned extension with its own clock/counter and loss accounting. Do not fabricate extra instruction retirements or insert zero-byte tick records into `events-2`.

For room transitions, record the request as a committed pending transition only when its native effect is actually implemented. Record each later phase change with before/after room-context identity and phase. Static room-catalog facts, planned routes and decoded object IDs are not proof of current room state or instantiated objects.

## Pinned references

All references below use ScummVM v2.9.0 commit `38af1883a2eb7a622c31bfc3708888bbcc47db48`:

- [`room.cpp`](https://github.com/scummvm/scummvm/blob/38af1883a2eb7a622c31bfc3708888bbcc47db48/engines/scumm/room.cpp): `startScene`, `setupRoomSubBlocks`, `resetRoomSubBlocks`, old-bundle room sound/script resource lists.
- [`script.cpp`](https://github.com/scummvm/scummvm/blob/38af1883a2eb7a622c31bfc3708888bbcc47db48/engines/scumm/script.cpp): `runScript`, `runScriptNested`, `executeScript`, `runAllScripts`, `runExitScript`, `runEntryScript`, `killScriptsAndResources`.
- [`script_v2.cpp`](https://github.com/scummvm/scummvm/blob/38af1883a2eb7a622c31bfc3708888bbcc47db48/engines/scumm/script_v2.cpp): v2 `loadRoomWithEgo`, `walkActorTo`, `waitForActor`, `startScript`, `stopScript`, `chainScript`.
- [`script_v5.cpp`](https://github.com/scummvm/scummvm/blob/38af1883a2eb7a622c31bfc3708888bbcc47db48/engines/scumm/script_v5.cpp): `o5_loadRoom`, which is mapped into the v2 opcode table.
- [`actor.cpp`](https://github.com/scummvm/scummvm/blob/38af1883a2eb7a622c31bfc3708888bbcc47db48/engines/scumm/actor.cpp): `Actor::startWalkActor` and subsequent per-frame movement state.

This document is a design/handoff aid. It does not claim that any of these scheduler, transition or motion phases have been implemented in the current QEMU pilot.
