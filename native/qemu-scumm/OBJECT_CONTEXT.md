# Source bound object context

`object_context` is an opt-in addition to the full SCUMM catalog. It describes
local object slots and inventory OBCD copies by referring to resources already
admitted in `resource_context`. It stores no room or game bytes in the catalog.

## Catalog shape

```json
{
  "object_context": {
    "schema": "fdisbull-scumm-object-context-1",
    "version": 2,
    "dialect": "classic",
    "initial_epoch": 4,
    "old_bundle": true,
    "global_object_count": 300,
    "local_complete": true,
    "inventory_complete": true,
    "inventory_ids": [12, 0],
    "room_sources": [{
      "version": 2, "dialect": 0, "old_bundle": true, "resource_kind": 1, "resource_id": 45,
      "view_id": 536870913, "generation": 3,
      "resource_sha256": "<64 lowercase hex digits>",
      "local_slot_count": 4, "local_slots_complete": true,
      "local_slot_occupied": [1, 0, 0, 0]
    }],
    "rows": [
      {
        "copy_kind": 0,
        "slot": 1,
        "object_id": 12,
        "object_kind": 0,
        "present": true,
        "floating": false,
        "bytes_available": true,
        "source": {
          "version": 2,
          "dialect": 0,
          "old_bundle": true,
          "resource_kind": 1,
          "resource_id": 45,
          "view_id": 536870913,
          "generation": 3,
          "source_local_slot": 1,
          "resource_sha256": "<64 lowercase hex digits>",
          "offset": 4096,
          "size": 28,
          "span_sha256": "<64 lowercase hex digits>"
        }
      }
    ]
  }
}
```

`global_object_count` must match the full global owner/state table. The loader
binds `initial_epoch`, `version`, `dialect`, and the outer catalog SHA-256 to the
admitted `FullResourceRuntime`. A source row must identify an available room
resource by kind, ID, view ID, generation, and full-resource SHA-256. The loader
checks both the full resource and the exact bounded span before copying it.
The room_sources entry binds a complete pre-load physical slot occupancy map
to the exact source room; one unique ordered entry is required for each represented
source room. The bitmap is a catalog-bound authored initial-model assumption; it is not proof of historical engine occupancy. Occupancy is not inferred from current rows. Native copy kind and slot describe initialized backend state. The span verifier
replays first-free physical-slot allocation and confirms that source-local slot and object identity
match the parsed room OBCD mapping; byte hashes alone do not establish which
object a span belongs to. Inventory copies retain their original local slot
identity separately from their destination inventory slot.
The `536870913` view ID above is illustrative; production code views use the
high immutable-ID namespace beginning at `1 << 29`.
OBCD spans are at least 13 bytes; class bits come from byte 6 and preposition
bits from byte 12. Span size is bounded to 65,535 bytes and aggregate copies to
16 MiB.

Rows are ordered by numeric `copy_kind` (0 local, 1 inventory) and then by
strictly increasing slot. Duplicate object IDs are allowed. Local slot zero is
retained for source cleanup behavior but is excluded from `getObjectIndex` and
room lookup. Inventory slot zero is valid. Inventory rows must match the ID in
the corresponding `inventory_ids` slot. Each available copy is mutable native
state with a separate immutable source span identity. Exact aliases between local
OBCD spans share the same mutable backing bytes; inventory copies retain their
own backing even when their source span aliases a local copy. Partial overlaps
within one room resource are rejected at admission. An unavailable copy has
`bytes_available: false` and omits `source`; its selected row blocks access
instead of falling back to a duplicate object.
Admission initializes a copy from that verified source span. It does not accept
an arbitrary already-mutated inventory OBCD snapshot. Starting from a checkpoint
with prior inventory/OBCD mutations requires replaying those source-bound
mutations or a separately authenticated current-copy input before it can be
represented; the catalog alone cannot claim that state.

`local_complete` and `inventory_complete` state whether the supplied rows are
complete for their respective tables. A false value leaves those dependencies
unknown; absent rows are never treated as proof that a source object does not
exist. The isolated JSON parser constructs the bounded `ObjectContextSpec`; the full
catalog loader must call it only after binding the resource runtime. `object_kind`
is numeric (0 foreground, 1 background, 2 actor); source `resource_kind` 1 is
room, and source `dialect` is numeric (0 Classic, 1 NES, 2 C64). Source version, dialect
and explicit old-bundle flag must equal the containing context profile. The
genuine room verifier currently supports only v2 Classic old-bundle rooms.

## Execution and evidence

`object_context_bind` reads the already authoritative owner/state arrays and
constructs the portable lookup view. It does not copy or replace those arrays.
`object_context_stage` validates version, dialect, catalog hash, object epoch,
slot generation, code view and PC interval through the caller's instruction
validator before returning an `OIResult`. Owner and state changes are linked to
the instruction identity; OBCD and inventory copy changes carry their room
resource identity and generation. The staged pickup contains a concrete copy of
the selected current local OBCD span for its inventory slot.
The validator must bind the callsite's resolved operands to the decoded
instruction, not only match its PC and code view.

A stage with `required_hooks` is not a committed result. Current owner and pickup
paths request object-script stop, dirty rectangle, draw-queue clear, inventory
redraw, or floating-resource removal as the pinned source requires. The native
owner must perform those hooks before applying owner/state arrays or inventory
copies. No scheduler script 0/1 is requested: v0–v2 `runInventoryScript` redraws
the inventory. The portable module does not call QEMU devices or mutate live
state.

The stage/apply contract is synchronous: the dispatcher must apply a hook-free
preposition result during the same instruction dispatch and pass the same live
callsite validator. A runtime mutation generation rejects a stage after another
preposition mutation; reset advances the object epoch and clears that generation.
v0 operations using the implicit command object require an explicitly known
command-object binding.

`object_context_reset` restores the admitted OBCD copies and the supplied
initial owner/state arrays under an expected/new epoch. The deterministic
checkpoint digest includes owner/state bytes, inventory IDs, row identities,
source spans, and hashes of current mutable copies; it does not export OBCD
bytes. The separate OCTX v3 snapshot adds native-derived class and preposition
bytes to each row, so a host consumer can bind those exposed values to the
checkpoint digest without exporting OBCD bytes. This is logical scene state,
not a rendering or complete-history claim. The current object preposition field ID is a proposed SCENE extension
(value 18) and must be added to the shared object-field serializer before an
integrator emits it.

## Host verification

`test_object_context_build.py` compiles both portable logic and source-bound
context fixtures with strict C11 warnings and AddressSanitizer/UndefinedBehaviorSanitizer.
The fixture uses synthetic bytes only. It checks provenance, owner-routed local
versus inventory lookup, missing-source behavior, pickup copy staging,
non-mutating hook waits, checkpoint digest, reset, and stale epochs.
