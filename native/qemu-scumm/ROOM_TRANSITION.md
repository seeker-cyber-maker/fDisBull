# SCUMM v2 room-transition reference effects

`room_transition.py` builds a deterministic host-side phase ledger and validates
ordered receipts. It records the pinned interpreter's effect order for a
source-bound, already cataloged **nonzero** room. It does not run the guest,
execute scripts, load or mutate room state, or prove a transition completed.
It is not the native loader's resource preflight, mutation order, or atomicity
contract. Native code may validate/admit its full target before making any
observable state changes; this host ledger must not be used to relax that
requirement.

## Reference effect order

The order below follows ScummVM v2.9.0, commit
[`38af1883a2eb7a622c31bfc3708888bbcc47db48`](https://github.com/scummvm/scummvm/tree/38af1883a2eb7a622c31bfc3708888bbcc47/engines/scumm).
The v2 opcode table maps `0x72` and `0xf2` to `o5_loadRoom`; that handler reads
`getVarOrDirectByte(PARAM_1)` and calls `startScene(room, nullptr, 0)`
([`script_v2.cpp:180-184, 340-344`](https://github.com/scummvm/scummvm/blob/38af1883a2eb7a622c31bfc3708888bbcc47/engines/scumm/script_v2.cpp),
[`script_v5.cpp:1780-1818`](https://github.com/scummvm/scummvm/blob/38af1883a2eb7a622c31bfc3708888bbcc47/engines/scumm/script_v5.cpp)).

1. Invalidate the active room, floating-object, or local caller before the exit
   script: `startScene` clears its arrays and current-script context
   ([`room.cpp:58-72`](https://github.com/scummvm/scummvm/blob/38af1883a2eb7a622c31bfc3708888bbcc47/engines/scumm/room.cpp)). A global caller is not invalidated here.
2. Set `VAR_NEW_ROOM`, then run the old room exit script while the old room
   remains the current room ([`room.cpp:75-78`](https://github.com/scummvm/scummvm/blob/38af1883a2eb7a622c31bfc3708888bbcc47/engines/scumm/room.cpp)).
3. Stop room/floating-object/local script slots and clear their arrays; global
   slots survive. Room-owned local names may be released when unowned. This is
   not a claim that every old room resource is evicted from the resource cache
   ([`script.cpp:1058-1080`](https://github.com/scummvm/scummvm/blob/38af1883a2eb7a622c31bfc3708888bbcc47/engines/scumm/script.cpp)).
4. Publish `_currentRoom`, `VAR_ROOM`, mapped `_roomResource`, and
   `VAR_ROOM_RESOURCE` before requesting the target resource
   ([`room.cpp:149-168`](https://github.com/scummvm/scummvm/blob/38af1883a2eb7a622c31bfc3708888bbcc47/engines/scumm/room.cpp)).
5. Admit/load the target resource and clear old room objects. For nonzero
   rooms, inspect the room header/scripts/directories, reset room subblocks,
   initialize background buffers, then reset target room objects
   ([`room.cpp:165-186`](https://github.com/scummvm/scummvm/blob/38af1883a2eb7a622c31bfc3708888bbcc47/engines/scumm/room.cpp)).
6. Set room camera defaults and show existing actors. For v2,
   `startScene` sets normal camera mode and centers Y; it only centers X for
   versions above 2. Plain `load_room` does not place or walk ego at an object
   ([`room.cpp:193-207, 214-232`](https://github.com/scummvm/scummvm/blob/38af1883a2eb7a622c31bfc3708888bbcc47/engines/scumm/room.cpp)).
7. Run the room entry script (variable script, inline `ENCD`, then secondary
   entry script where present), followed by global script 5 for v1/v2
   ([`script.cpp:1025-1044`](https://github.com/scummvm/scummvm/blob/38af1883a2eb7a622c31bfc3708888bbcc47/engines/scumm/script.cpp),
   [`room.cpp:238-240`](https://github.com/scummvm/scummvm/blob/38af1883a2eb7a622c31bfc3708888bbcc47/engines/scumm/room.cpp)).

The planner intentionally puts `publish_current_room` before target admission
to preserve this reference effect order. That is not a recommendation for
native mutation order: a native transition can and should reject an unavailable
or malformed target before publishing any state. The planner expects a target
catalog produced by the whole-resource-bound host parser, so its existence does
not itself establish native admission or execution.

For nonzero v1/v2 rooms, `startScene` calls global script 5 unconditionally
after entry handling (`room.cpp:238-240`). Therefore this is a required phase,
even if the supplied catalog says script 5 is unavailable. Such a plan remains
pending at `run_global_script_5`; validation rejects a committed receipt for
that phase until a new plan is built with the dependency available. Entry and
exit spans may be absent; global script 5 is not an optional success.

Plans are validated against the exact current phase sequence and digest. Plans
and receipts created with the former phase order are rejected; regenerate the
plan and its receipts after this ordering correction.

## Explicit boundaries

- Room 0 is a no-resource state, not a target room catalog. In `startScene(0)`,
  ScummVM clears `ENCD`/`EXCD` offsets and room object count, then returns before
  room setup, entry, or script 5 ([`room.cpp:165-173`](https://github.com/scummvm/scummvm/blob/38af1883a2eb7a622c31bfc3708888bbcc47db48/engines/scumm/room.cpp)).
  `current_room=None` means that no prior source-bound snapshot was supplied;
  it is not a room-0 transition plan. `plan_room_transition` does not model room
  0 as a target.
- `loadRoomWithEgo` is a separate opcode path. After `startScene`, its v2
  handler places ego at the entry object, sets direction and camera follow,
  optionally requests a walk, then calls global script 5 again
  ([`script_v2.cpp:1421-1464`](https://github.com/scummvm/scummvm/blob/38af1883a2eb7a622c31bfc3708888bbcc47db48/engines/scumm/script_v2.cpp)).
  The planner covers only the `load_room`/`startScene(room, nullptr, 0)` effect
  slice; it does not model that second call or actor placement.
- `complete` means all required host receipts were supplied for this ledger. It
  does not mean native state changed, a game tick elapsed, scripts completed,
  actors moved, or the room became playable.
- Missing entry/exit scripts are optional phases only when the catalog reports
  their absence. Script execution is never inferred from a catalog span.

Run the existing host tests with:

```sh
python3 -m unittest test_room_transition.py -v
```
