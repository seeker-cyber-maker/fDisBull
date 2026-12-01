# SCUMM v2 room catalog inspection

`room_catalog.py` provides a bounded, read-only inventory of legacy Amiga SCUMM v2 room resources. It is the next host-side preparation step for room/object lifecycle work. It does not execute a room transition, instantiate objects, run room scripts, decode object images, or advance an actor.

## Source and resource binding

Call `inspect_room_catalog(room_bytes, room_id=..., source=..., resource_entry=...)` with:

- the complete immutable decoded old-bundle room resource, including its four-byte resource header;
- the exact isolated v2 processor source identity;
- the admitted room-bank entry for the same room ID, including `type`, `id`, `size`, `available`, and `sha256`.

The parser checks the room length word, complete resource size and SHA-256 against the bank entry. It refuses a different room ID, unavailable entry, or modified bytes. The manifest/receipt identity remains the caller's admitted source context; this host parser does not authenticate the original publisher or independently parse the ADF/index files.

## Facts extracted

| Field | Meaning |
| --- | --- |
| `dimensions_pixels` | Little-endian width and height at the v2 room header offsets |
| `room_image_offset` | Stored room image offset; image bytes are not decoded |
| `room_scripts.exit` | Optional bounded `EXCD` body span, ending at the stored `ENCD` boundary |
| `room_scripts.entry` | Optional bounded `ENCD` body span to the end of the room resource |
| `object_directory` | Two independent offset arrays beginning at byte 28: `OBIM` pointers followed by `OBCD` pointers |
| `objects[].obcd.object_id` | Object ID word at `OBCD + 4`, with the complete length-bounded OBCD span and SHA-256 |
| `objects[].obim.offset` | Raw OBIM pointer only; v2 OBIM pointers are not uniformly prefixed by a length word |
| `dependencies.sound_resource_ids` | Ordered sound IDs following the object offset arrays |
| `dependencies.script_resource_ids` | Ordered global script IDs following the sound IDs |
| `walkboxes` | Independently admitted walkbox/matrix boundaries from `navigation.inspect_room` |

OBIM and OBCD offsets are independent and may alias. The parser preserves such aliases instead of assuming disjoint storage. It also preserves duplicate object IDs rather than silently deduplicating source facts.

The room object table and room-associated resource lists follow the pinned old-bundle v2 layout in ScummVM's `room.cpp` and `object.cpp`. The script IDs in this directory are resource dependencies; they are not the same thing as `_localScriptOffsets`, which are populated from `LSCR`/`LSC2` blocks in other layouts. `EXCD` and `ENCD` are separate inline room-script spans. Room transitions in `startScene` also perform exit-script handling, script/resource cleanup, room reset, object setup, actor placement and entry-script handling. These operations are deliberately not collapsed into this static inventory.

Corpus-level qualification is outside this source document. The synthetic unit tests do not establish complete target coverage, image decoding, room pixels, object visibility, live room state, actor placement or native transitions.

## Tests

```sh
python3 -m unittest discover -s native/qemu-scumm -p 'test_room_catalog.py' -v
```

Five synthetic groups cover source and bank binding, object offsets and IDs, aliased extents, optional entry/exit scripts, strict directory bounds and whole-resource mutation. They do not qualify complete original-game behavior.
