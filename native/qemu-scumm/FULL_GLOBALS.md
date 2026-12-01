# Full-profile global scripts

The optional `v2-global-pass` scheduler extends the full logical profile with
immutable, catalog-bound global script bodies. It currently admits version 2.
The root kernel is script `root_script_id`; each resource row has `type` equal
to `script`, a distinct nonzero `id`, its raw code `size` and `sha256`, and a
catalog-relative `path`. Resource IDs cannot repeat the root ID. The loader
validates every file before exposing the bank. Resource rows represent complete
code bodies, not inferred function extents.

The stopped CPU accepts `scumm-full-pass=true` to start the next ascending slot
pass. A started child runs immediately without recursively entering TCG. Yield
and return restore the nearest live caller, and scanning continues above the
current pass position. A slot allocated below that position is eligible on the
next pass. A nonrecursive same-ID start invalidates the prior generation.
`stopScript` stops the selected global slot, `chainScript` replaces its current
context, and `isScriptRunning` reads live slot state. Blocked or faulted
execution stays latched until restart. `cont` resumes an
active pass or a budget stop; it does not initiate another pass.

`scumm-full-scheduler-json` exposes pass, slot, generation, PC and global
retirement watermark. `scumm-full-resources-json` exposes the immutable source
identities and current residency with the same observation checkpoint as full
state. Both snapshots include a resource table SHA-256 over catalog-order rows,
each encoded as little-endian uint32 script ID, little-endian uint32 view ID,
and one resident byte. Restart resets residency and slots while preserving immutable view IDs.
`scumm-full-source-view` selects an admitted view for the stopped source decoder;
zero selects the active view. Source-relative PCs and whole-resource/body hashes
remain distinct. SCENE records include a script-residency change bound to the
resource view and hash. Pending services retain the requesting slot generation
and source view until their reply commits or reset invalidates them.

This is a global-script execution scope. Room, object-entry, actor, timing and
other handler families require their respective runtime contexts; decoded
instructions can remain pending. The full opcode integration is in progress.

The countdown-only clock accepts a stopped `scumm-full-clock` JSON string with
`epoch`, strictly increasing `id`, and `delta` from 0 through 15. The ID names
the caller input; it is not elapsed wall time. Each waiting slot decrements
atomically in that input, remains paused at exactly zero, and becomes runnable
when its delay falls below zero. The scheduler snapshot and full state bind
clock epoch and last input ID to their checkpoint. Reset advances the clock
epoch and invalidates stale inputs. The clock does not update engine timer
variables or choose game-specific wall-clock cadence.

SCENE clock records use phase 4, carry the input identity and affected slot's
view, generation and continuation PC, and contain no instruction bytes or
DISASM retirement. The current capability covers v2 global-script delays;
other profiles and full engine-cycle timing remain pending.
