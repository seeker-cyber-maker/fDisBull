# Object inventory headless adapter

`object_inventory_headless.c` is an isolated in-process adapter for early
Classic v1/v2 with old-bundle room objects and a hidden inventory interface.
It is not wired into the CPU and does not claim full owner or pickup coverage.

## Bounded implemented plans

- A nonzero `setOwnerOf` stages the owner-table write. The v1/v2 engine
  factory uses the v2 handler; inventory redraw resets the hover box before
  the hidden-interface early return.
- Owner zero requires either a live scheduler whose bounded slots are all
  global or the CPU-derived isolated-root proof. That proof binds the raw root
  view/resource, code/resource hashes, slot 0/generation 0, disabled
  scheduling, no multiglobal profile, no root slots, and zero script resources;
  the helper captures it at stage and revalidates every field at apply. A
  supplied scheduler always takes precedence, so a mixed or unknown scheduler
  cannot be overridden by the root proof. Missing proof remains an execution
  scope dependency. Inventory removal and floating-resource nukes remain
  pending before that later scope check. For a
  room-owned object, the complete local table must be bound to the current
  room. A complete empty local table needs no room value because there are no
  local rows to inspect; an unknown or incomplete table remains pending.
- Pickup first uses the source's local-object selection. Missing-local and
  already-inventory paths are successful no-ops before room, ego, or UI
  dependencies are read. Mutating pickup stages the copied inventory OBCD
  from the earliest room-directory occurrence, dirty geometry from the
  lowest positive physical local slot, and interpreter selection from the
  independently bound object table. A duplicate-ID fixture keeps those
  selections distinct.
- Mutating pickup stages owner/state updates, inventory copy, dirty-strip
  bitmap, redraw counters, background invalidation, draw-queue clear and
  hidden-inventory hover reset as one checked in-process commit. Strip
  counters increment for every visited strip, including an already-dirty
  strip; the source's unsigned 32-bit counters wrap modulo 2^32.
- The caller supplies transient room and ego reads from the owning engine.
  They remain signed 32-bit until source bounds are checked, and are re-read
  on apply. Object and UI epochs are captured and validated independently.
  Staged no-ops are also revalidated and do not advance generations.
- Pickup validates local selection, room/resource provenance and dirty-source
  geometry before requiring a valid ego owner. The copy-protection state hook
  follows that owner validation; active-inventory UI rejection follows the
  hook. A resolved positive ID above 65535 cannot equal any uint16-backed
  local object ID and takes the source's no-match no-op path.
- Pickup of object 182 or 193 requires the copy-protection policy to be bound.
  When protection is enabled, the source game-specific state hook is skipped,
  so no game identity is needed. If protection is disabled, the game identity
  must also be known; the Maniac special hook remains pending.

## Pending boundaries

Active inventory UI requires renderer/layout state and is not modeled. NES
pickup sound is not modeled. Inventory deletion needs authoritative
`rtInventory` residency/ownership and version-specific compaction state.
Floating object removal needs `rtFlObject` identity and lock/nuke state.
Owner-zero with any non-global live scheduler slot remains pending until its
script stop and cleanup behavior is implemented. These limitations do not
turn into successful acknowledgements.

The pinned source references are under
`verification/object-verification/reference/`: `object.cpp` 98-211 and
1231-1255, `script_v2.cpp` 1466-1473, 1587-1612 and 1698-1705,
`verbs.cpp` 423-455, and `object.cpp` 1019-1048. For v1/v2 the factory
constructs `ScummEngine_v2`, so these handlers and the v2 variable map apply
to both versions. In the explicit old-bundle profile, the source pointer
moves back two bytes before reading x at pointer+9 and width at pointer+11;
the admitted raw OBCD fields are bytes 7 and 9. Later-bundle layouts are
unsupported. No original game bytes are included in the module or tests.

Run the portable sanitizer fixture with:

```sh
python3 -m pytest -q native/qemu-scumm/test_object_inventory_headless_build.py
```
