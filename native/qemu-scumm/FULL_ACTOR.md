# Full-profile actor context

An optional `actor_context` in the full catalog binds an explicit game profile,
actor count, ordered initial actor rows and room/ego context. The loader checks
field types and widths before exposing the catalog. The profile and actor count
are supplied inputs; the runtime does not infer them from a physical backing
array or script bytes. An optional `ego_var` binds that context to a full-width
variable. Index 0 models the early SCUMM VAR_EGO mapping; other indices are
explicit injected remappings. Startup and reset initialize the bound variable
from the catalog. Values outside the admitted actor IDs remain full-width in
the variable table and cannot match any actor. Without `ego_var`, ego is a fixed
injected context.

`scumm-full-actors-json` reports the current logical actor table at the same
catalog, epoch, control-generation, retirement, PC and view checkpoint as full
state. Both expose `actor_state_sha256`, computed over the fixed little-endian
12-byte context prefix and 40-byte per-actor records documented by
`full_actor_snapshot_encode`. Reset restores the supplied initial state.

The bounded native slice supports the source-verified actor sound and talk-color
scalars, off-room walk/placement and the qualified direction/animation cases.
It emits typed signed before/after SCENE changes when enabled. Operations
requiring unavailable geometry, costume assets, tick progression or other
game-specific context remain pending; they do not retire as completed effects.
This logical snapshot does not claim rendered actor pixels or complete actor
behavior.

Catalogs may explicitly select actor `snapshot_version: 2` for 16-bit costume
values. The v2 getter uses 41-byte records; omitted version selects the original
40-byte v1 encoding and limits initial costume values to 255. Actor scalar
queries use the admitted state and preserve full signed result values. Coordinate
queries that require object lookup stop with a named context dependency.

An optional actor-major palette contains 256 uint16 entries per actor. Its
separate getter and full-state hash bind the current table to the same checkpoint.
Source-verified v1/v2 palette assignments update this table and redraw state;
reset restores the catalog values. Missing palette context is reported as an
unretired dependency, and the current slice leaves asset-backed costume and
rendering behavior pending.

An optional `names_enabled` with explicit `name_translation:false` admits
source-bound classic actor-name spans. The names getter and full-state digest
retain each name's immutable view and body provenance independently; reset
clears the name table. The full-profile decoder retains source-bound instruction extents through the
65536-byte body limit. Long DISASM records resolve their exact bytes from the
immutable view; QEMU's TB page tracking covers a bounded prefix. Translation
and resource bodies beyond the 65536-byte admitted limit remain pending.

For Classic v1/v2 animation stop, an optional ordered `animation` context binds
each actor's stand frame and walk-script ID. The asset-free path clears movement
when the reference permits it; missing or redirected frame context, a nonzero
walk script, in-room costume dependencies and non-Classic dialect behavior stay
unretired with explicit needs. This is a bounded animation-control operation,
not costume playback or rendered animation.
