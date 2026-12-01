# Room-backed executable views

For the explicitly authored Amiga v2 room profile with a full scheduler and resource catalog, available room resources receive machine-owned read-only guest mappings. The source owner remains the existing resource catalog entry. The view planner checks the complete raw resource SHA and exact mapped bytes, derives the EXCD and ENCD offsets from the room header, and interns typed views over the actual mapped resource. Missing, absent and malformed inputs do not create a view. Physical mapping is not logical residency and does not execute or load a room.

A room-scope scheduler slot can select only a view bound to its entry identity, room and slot generation, with the actual resource still resident and its catalog identity and reset epoch unchanged. A missing or stale binding blocks selection before changing the active source. The prior instruction's event is finished before a captured-mode pause; mask-off execution pauses at the same boundary. Reset clears bindings. There is no child-launch or transition coordinator in this slice, and no LOADROOM is retired by this machinery.

The QEMU-linked boundary test uses the real helper and scheduler boundary with a stubbed preceding instruction and observer/pause hooks. It verifies pause and prior-source preservation across four masks, not a guest transition or original-game history.
