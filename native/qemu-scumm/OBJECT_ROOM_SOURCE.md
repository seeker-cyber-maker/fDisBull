# Source-bound room OBCD span verification

`object_room_verify_obcd_span()` is a drop-in `ObjectContextVerifyOBCDSpan`
callback for the old-bundle v2/classic room format. It parses the complete
admitted room resource again, verifies the whole-resource and exact-span hashes
through the caller's SHA-256 verifier, and checks the requested object ID,
source offset, extent, resource identity, and physical local slot. It preserves
duplicate object IDs and exact aliased OBCD spans because room directory
occurrence and physical slot identify the actual row. The mutable object
context shares exact local aliases and rejects partial overlaps.

## Slot meaning

`ObjectContextSourceSpan.source_local_slot` is the physical `_objs[]` slot
assigned by the pinned `findLocalObjectSlot()` loader. Slot 0 is reserved.
It is not a zero-based index into the room's OBCD offset array. The adapter
requires `local_slots_complete=1` and a complete pre-load occupancy bitmap and
replays the loader's first-empty-slot search from slot 1 in directory order. This lets an existing
occupied slot shift a room directory occurrence to a later local slot without
mistaking the raw directory index for object identity. For local-copy rows,
`ObjectContextRowSpec.slot` must equal the physical source local slot. Inventory
copy slots remain an independent namespace; their source local slot points to
the original room object that supplied the OBCD bytes.

The row's `source.version`, `source.dialect`, and explicit `old_bundle` flag
must match the admitted object context. This parser requires `old_bundle=1`;
that source reset path reads the object ID at OBCD +4. Other v2/classic room
layouts may put the ID elsewhere and remain unadmitted. `ObjectRoomSourceProfile`
also binds the complete occupancy bitmap to exact room kind, ID, view ID,
generation, and full-resource hash, so a map from another room cannot be reused.
Version 0, version 1, NES, C64, incomplete local-slot occupancy, and room
formats outside this parser remain unadmitted.

The parser replays every directory occurrence, validating its OBCD pointer,
extent, and ID before claiming a physical slot. A zero ID leaves the allocated
slot empty, allowing a later occurrence to reuse it. This matches the loader
and handles duplicate IDs by the final physical-slot assignment. The object
context mutable model shares exact local-span aliases and rejects partial
overlaps; inventory copies remain independent.

The caller supplies `ObjectRoomSourceProfile.verify_bytes`; production use
must bind it to the same SHA-256 verifier used for the immutable resource
catalog. The portable fixture uses a deterministic test callback and does not
qualify a live QEMU catalog adapter. The object context core already verifies
both hashes and copies bytes only after this object-identity callback accepts.

## Snapshot format change

Object context snapshots now use `OCTX` encoding version 2. The header includes
the `old_bundle` profile flag. Each object row includes three source-profile
bytes, `source_version`, `source_dialect`, and `source_old_bundle`, after
`source_local_slot`; the serialized fixed row size is 243 bytes. This prevents
equal resource/span hashes in different decoder profiles from sharing a
checkpoint identity.

## Pinned source basis

ScummVM is pinned at commit `38af1883a2eb7a622c31bfc3708888bbcc47db48`.
`engines/scumm/object.cpp:920–934` reads the old-bundle object directory and
selects one physical local slot per directory occurrence;
`object.cpp:1928–1940` defines the first-empty search starting at slot 1.
`object.cpp:1019–1033` subtracts two bytes for `GF_OLD_BUNDLE` before the
version 2 object ID read, yielding the actual OBCD ID word at offset +4.
The pinned upstream source files have the following SHA-256 digests.

- `object.cpp`, SHA-256 `41444e972f686715aa82d8cc7ce8e054c0c117a27da068a5ae8649cd0ce633fa`.
- `room.cpp`, SHA-256 `d38cc1bf0bfe4e7f1feb5fac28837691511cc937cbc0984ca8fa14856a587e0a`.

The existing local parser/room preflight is
`overlay/target/scumm/room.c` (SHA-256
`8cc46ed9051255e22967d1b9acbf3cd821f0fe374af29425530ce68ca38d1ac4`), and
the host source-bound inventory is `room_catalog.py` (SHA-256
`4fd7aceeea4a408e831c6e602cd9c344400b32d75837411bdbd2c334d54d541d`). Both
parse the two old-bundle offset arrays from byte 28. The helper deliberately
checks the authoritative source local-slot allocation rather than treating a
directory index as the physical object slot.

`test_object_room_source_build.py` compiles the parser adapter and authored
fixture under strict C11, AddressSanitizer, and UndefinedBehaviorSanitizer. It
covers duplicate IDs, shifted slot allocation, wrong-slot/right-ID and
right-slot/wrong-ID rejection, identity/hash mismatches, malformed extents,
profile mismatch, reserved slot 0, and aliased directory offsets. No guest was
launched; same-dispatch live callsite re-decode/resolve remains an integration
validator owned by the native CPU seam.
