# Early object position query helper

`object_position_query.{h,c}` is a pure, source-bound implementation of the
early `getObjX` / `getObjY` read used by `o2_getActorX` / `o2_getActorY`. It is
not connected to the CPU dispatcher. Its input object tables must already be
bound from `ObjectContextRuntime`, and actor state must be the authoritative
`ActorLogicState` snapshot. A missing or unauthenticated source row produces a
context need; the helper never invents object coordinates.

The helper supports v0 Classic with typed object identities and v1/v2 Classic
with the old-bundle layout. It uses the existing `oi_where_is` routing, so
v0 background objects bypass the global owner table, v1/v2 IDs below the
initialized actor count are actors, inventory-owned objects follow their
owner only when that owner is an actor in the current room, and room/floating
objects use the highest matching local slot selected by the object model.
Actor coordinates are the raw signed `getRealPos()` values. Object coordinates
are derived from the admitted source OBCD copy and returned in the v1/v2
coordinate units used by the query handlers.

For v0 objects with no actor direction, the source returns the center of the
object rectangle before applying the x/y shifts. Other early profiles use the
OBCD walk-to point. The helper reads only these values; object movement,
`drawObject` position mutations, room transitions, actor placement, walking,
box adjustment, camera motion, and rendering are outside this unit. Until the
runtime tracks position mutations in the same authoritative object rows, callers
must only use it when no unsupported position-changing instruction has retired
since those rows were initialized. NES/C64 and non-old-bundle profiles are
unsupported.

## Pinned source basis

The reference files were read from the locally pinned ScummVM checkout at
`38af1883a2eb7a622c31bfc3708888bbcc47db48` and preserved under
`verification/object-verification/reference/`:

| File | SHA-256 | Relevant source |
|---|---|---|
| `object.cpp` | `41444e972f686715aa82d8cc7ce8e054c0c117a27da068a5ae8649cd0ce633fa` | `getObjectIndex` 331–342; `whereIsObject` 344–371; actor/object routing 405–435; object coordinate extraction 442–505; `getObjX/Y` 1625–1655; v0 actor identity conversion 1600–1610 |
| `script_v2.cpp` | `41f59ce1631eedd41704ce07b370ead262447abb1c05e50b7506033974c41432` | query handlers `o2_getActorX/Y` 1351–1365 |
| `script_v0.cpp` | `15346ffb7fc17f34c5e0700ddc5aacc404cac436c60b54ccb9fc0ee3d840d323` | v0 dispatch aliases `0x47/0xc7` 125/285; typed object use in object-directed handlers 517–529, 743–756 |
| `actor.h` | `bd9b27dd2d45113954084760d1c95f76d5d8ae6a80df75a1bfeb5e0aebecce04` | v1/v2 scale constants 38–44; `getPos` scaling and raw `getRealPos` 268–279 |
| `object.h` | `7c984b8070d96ed98d213c71dffff207359bce6d2261f89a977c8b76776618e0` | `OBJECT_V0(id,type)` and FG/BG/actor kinds 27–44; `ObjectData` fields 67–74 |

`ScummEngine_v0::resetRoomObject` reads typed identity and the v0 position
fields at `object.cpp` 996–1017. Inherited v1/v2 `ScummEngine_v4::resetRoomObject`
normalizes `GF_OLD_BUNDLE` by subtracting two bytes, then reads the early
position fields at `object.cpp` 1019–1063. This is why the v1/v2 raw-span
offsets in the helper use x/walk-x at +7/+11, y/walk-y at +8/+12 and direction
at +13.

## Portable check

The authored C fixture can be built without QEMU or original game data:

```sh
cc -std=c11 -Wall -Wextra -Werror -pedantic \
  -I native/qemu-scumm/overlay/target/scumm \
  native/qemu-scumm/overlay/target/scumm/object_inventory_logic.c \
  native/qemu-scumm/overlay/target/scumm/object_position_query.c \
  native/qemu-scumm/overlay/target/scumm/test_object_position_query.c \
  -o /tmp/test_object_position_query
/tmp/test_object_position_query
```

These authored fixtures establish the helper's bounded arithmetic and routing
cases only; they do not qualify game-specific room resources or CPU integration.
