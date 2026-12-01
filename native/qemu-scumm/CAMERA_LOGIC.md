# Early SCUMM camera logic

This helper plans the logical camera effects used by the early v0–v2 opcode
families. It does not render frames, advance time, invoke scripts, or own the
runtime camera. `SCUMM_CAMERA_PLAN_READY` means the caller has a deterministic
plan; the caller must apply the listed typed effects through the live runtime
before retiring the source instruction. A cross-room follow request returns
`SCUMM_CAMERA_NEEDS_ROOM_TRANSITION` without changing the camera state.

The full runtime owns one authoritative camera state; full-profile control
getters derive the legacy `camera_mode` byte from it. Pan, set and bounded
room-scroll behavior have native qualification. The bounded Classic same-room follow and explicit frame paths use the separately
admitted UI and live actor/room contexts. Native qualification covers v1/v2;
cross-room transitions, active-interface drawing and rendering remain pending.

## Modeled operations

- Pan-to changes destination and mode but leaves current position unchanged.
- Set-at applies follow-mode distance behavior, current-position clamping, and
  the mapped scroll-script call when configured.
- Follow-actor models same-room trigger behavior, redraw and inventory-script
  requests. A target in another room is an explicit transition dependency.
- Room-scroll limits model the early roomOps bound-variable writes.
- Frame variable sync is separate from the camera move tick because the engine
  loop synchronizes the camera variable before moving the camera.
- Frame tick models strip alignment, follow thresholds, snap/step movement,
  logical viewport X/strip changes, and a due scroll-script call. It does not
  execute that script, calculate vertical viewport state or render pixels.
  Source-ordered traces retain intermediate changes even when the final value
  equals the initial value; capture-off plans perform the same state changes.

Inputs already contain resolved operands. Camera position fields narrow to
signed 16 bits after scaling and after each camera movement assignment,
matching the source `short` fields and `Common::Point` conversion;
room-scroll bound variables remain 32-bit values. Multiplication is checked
separately for signed 32-bit overflow. Missing profile, actor, room,
trigger, bound, scroll-script, or variable facts return a typed dependency and
preserve the input state. This is a bounded early profile; later engine
variants and renderer details are outside its contract.

## Pinned source basis

References are ScummVM commit
`38af1883a2eb7a622c31bfc3708888bbcc47db48`.

- `engines/scumm/camera.cpp`: `setCameraAtEx` 28–35, `setCameraAt` 37–55,
  `setCameraFollows` 57–80, `moveCamera` 86–155, `cameraMoved` 157–180,
  `panCameraTo` 182–186, and `actorFollowCamera` 187–197.
- `engines/scumm/gfx.h`: camera mode values and `CameraData` members at 119–146.
- `engines/scumm/actor.h`: `V12_X_MULTIPLIER` at 34–40 and v0–v2 `getPos`
  conversion at 252–259.
- `engines/scumm/script_v2.cpp`: `SO_ROOM_SCROLL` at 1422–1440,
  `o2_panCameraTo` at 1222–1223, and `o2_setCameraAt` at 1487–1488.
- `engines/scumm/script_v5.cpp`: actor-follow operand and call at 401–403.
- `engines/scumm/scumm.cpp`: early trigger defaults at 1932–1944, per-loop
  camera movement at 2953, and camera variable synchronization in
  `scummLoop_updateScummVars` around 3021.

The pinned `camera.cpp` SHA-256 is
`24b04151255585c79eb207f9c23dd3d8412cc72ec35dd87afc00f259e5adb73c` (9,906
bytes), recorded by the reference-source manifest. The companion local
reference files used for the other paths are from the same commit; their
manifested hashes are actor.h
`bd9b27dd2d45113954084760d1c95f76d5d8ae6a80df75a1bfeb5e0aebecce04`,
script_v2.cpp
`41f59ce1631eedd41704ce07b370ead262447abb1c05e50b7506033974c41432`,
script_v5.cpp
`ec5e3a55a952380ffa13c289f00317878a872454bdee797d9d1f9d9a5984a9b6`, and
scumm.cpp
`8f2059fc75525a170ca18df53da0a87e7e4dcb8f37dace577ee83037a5ae8fcc`.

## Verification and limits

`test_camera_logic.c` exercises pure-plan semantics and atomic dependency
failures. `test_camera_logic_build.py` builds the isolated helper with strict
compiler/sanitizer settings. No guest was launched. This helper is not yet
connected to the source decoder, live camera runtime, room transition system,
scroll-script scheduler, inventory redraw, or renderer; it does not establish
end-to-end opcode support.
