# Local QEMU DOS breakpoints and watchpoints

A stopped, active QEMU DOS child accepts the following local requests.

```python
point = debug.call("breakpoints.create", {
    "kind": "execution",
    "address": {"space": "segmented", "segment": f"0x{cs:04X}", "offset": "0x00000125"},
    "once": False,
})
debug.call("breakpoints.delete", {"breakpoint_id": point["breakpoint_id"]})
```

Use the loaded child's runtime segment. The segment and offset use exactly
four and eight hexadecimal digits after `0x`, respectively. The offset must
fit 16 bits. Omitting `once` selects a persistent trap. The DOSBox-X reference
adapter rejected linear execution addresses even though its parser accepts
linear addresses for other methods.

Creation checks the stopped real-mode CPU, CS cache, active PSP, allocation
chain and live initial image range. It projects the segment and offset to a
single QEMU virtual address in unpaged conventional RAM. Another CS:IP pair
reaching the same address can trigger it. The check establishes an address
within the loaded image. It does not attest instruction boundaries, reachability
or unchanged executable bytes. Task views and physical addresses are
outside this route.

## Use a project address

To set a point from the disassembly, pass `view="static"` to
`debug.breakpoint`, `debug-breakpoint` in JSON or the saved-script
`breakpoint` operation. QEMU still interprets an address with no view as
a native machine address. The DOSBox-X default is the project view.

```python
site = debug.registers(view="dos")
if site["project_address"] is not None:
    point = debug.breakpoint(site["project_address"], view="static")
    debug.delete_breakpoint(point["breakpoint_id"])
```

Choose an analyzed instruction. The address can be a project linear
address or an explicit project CS:IP. QEMU verifies the selected code
segment, original bytes including DOS relocations, live image range,
allocation and process identity immediately before insertion. This also
supports a verified in-place shrink. Active layers, task views, wrapped
offsets, changed instructions and ambiguous ranges prevent insertion.
A successful check applies at insertion. A later write can change the
code. The QEMU point remains an address trap. An explicit `once=True`
on this QEMU route uses the same one-shot lifetime as the execution RPC.

### Watch a project range

```python
watch = debug.breakpoint(buffer_address, view="static", access="w", length=4)
# After observing the stop, release all controls returned by the backend.
for item in watch["breakpoints"]:
    debug.delete_breakpoint(item["breakpoint_id"])
```

Use `r`, `w` or `rw` and a length from 1 to 256 within one current
image range. No disassembly is required for data. DOSBox-X creates one
point per byte and QEMU installs one interval. On QEMU, the top-level
`breakpoint_id` also identifies that single interval. Overlapping data
watches involving a client-owned point are refused. The
`breakpoints.create` RPC still accepts only one data byte.

QEMU reports the watch base under `watched_address`. For a single matching
multi-byte range, inspect `watch_range.start` and `watch_range.length`
in `session.status.last_stop` or the execution wait result. Both
`access_address` and `access_length` are null. A word store starting just
below the interval can trigger a stop. Inspect guest data separately.
Checkpoint restoration returns a new machine ID. A restored watch retains
its extent and loses its original client ID and project label.

The [native tests](../tests/test_qemu_dos_project_breakpoint_native.py)
cover a 256-byte buffer, a word crossing its selected boundary, read and
write watches after restore, two MZ placements and a static one-shot.
The [paired cases](../tests/test_paired_dos_project_breakpoint_native.py)
also observe original ATTT at 0723h, then watch all nine board cells
during W. The stop preempts QEMU's scheduled key release. The test drops
the unsent release, releases the existing hold and checks exactly one
turn with no pending input.

## Stop once at an instruction

Set `once=True` in the execution example above. The one-shot is removed
on the first verified execution hit. Check `breakpoints.once_kinds` in
the `agent.capabilities` reply for support in the current session.

The original stop retains its IDs. A separate `consumed_breakpoint`
records the control that was removed. A private CALL return control at
the same location survives until step-over cleanup. A shared trap cannot
certify a completed step-over. An earlier watchpoint, timer, timeout or
pause leaves the one-shot armed, even at the same PC. Unvisited controls
appear in `expired_breakpoints` on DOS exit or resident return. A failed
removal retains the observed event and closes the original machine.

Cancel an unvisited control with `breakpoints.delete`. A consumed one
needs no second deletion. Checkpoint creation, replacement and history
capture refuse an armed one-shot. See [automatic saves](DOS_FILE_LAYERS.md#automatic-safe-stops-and-keeps)
for the case where a DOS file flush occurs first.

The ATTT.COM test uses the same segmented one-shot on both engines
at 0723h. After the hit, it saves the four-move board, reopens the
project, checks the restored screen and completes the winning move.

## Watch one data byte

For a read, write or either access, use `r`, `w` or `rw` respectively.
Supply the live linear address of **one byte** within the same verified
DOS image. Its offset must have exactly eight hexadecimal digits after
`0x`. Do not pass `length`. For example, a COM client can watch a variable
at offset 0120h when the entry data segment still names that program.

```python
address = {"space": "linear", "offset": f"0x{ds * 16 + 0x120:08X}"}
point = debug.call("breakpoints.create", {"kind": "w", "address": address})
points = debug.call("breakpoints.list")["breakpoints"]
result = debug.run(timeout_ms=5000)
reason = debug.call("session.status").get("last_stop")
debug.call("breakpoints.delete", {"breakpoint_id": point["breakpoint_id"]})
```

The list shows `kind=watchpoint`, the requested `access` and `length=1`.
Overlapping data controls are refused while a client watch is installed.
An execution breakpoint may coexist with it. On a watch hit,
`last_stop.address` names the stopped PC, `watched_address` names the data,
and `breakpoint_ids` lists matching public data controls. `watch_access`
is the reported watch class. An `rw` hit alone cannot distinguish a read
from a write. Inspect memory and application results independently. No
instruction completion or causing instruction is inferred.

On an authored COM, DOSBox-X reported a step when single-stepping the first
write. Ordinary runs on both engines observed the data access. QEMU also
reported a separate plain trap at the same PC on the next continue after
one single-stepped watch. It remains a distinct `stopped` event. Inspect it
before continuing. The client does not automatically resume the guest.

## Continue to a persistent point

While the child is stopped, check `agent.capabilities` for
`breakpoints.async_persistent`. Use [the execution operation ID](QEMU_EXECUTION_RPC.md)
to collect the first stop, even if the child stops immediately. Delete a
hit point before continuing if you no longer want it. A pause and a
breakpoint can race. Check the returned `stop_reason` for the actual outcome.
One-shot controls and points created directly on the machine still require
a bounded run.

## Ownership

Create returns the canonical address, requested kind, once flag and opaque
breakpoint ID. Delete returns that ID and `deleted`. Both include cooperative
session revision fields, the native machine result and a copy of the alias.
Listing retains the QEMU linear address and adds `rpc_address` for these
controls. Delete accepts an exclusive local RPC or static alias from the same
session and DOS epoch. It refuses private, shared, stale and raw machine IDs.
The native mutation is never retried. An uncertain dispatch quarantines and
closes its original machine.

The serial paired gate is `tests/test_qemu_breakpoint_rpc_native.py` with
pytest `-x`, `FDISBULL_REQUIRE_QEMU_CONTROL_RPC=1`,
`FDISBULL_REQUIRE_QEMU_DOS_OS=1` and the paired DOS runtime inputs. It creates
a trap inside the authored COM callee, checks the early stop's ID, registers
and memory, removes the trap and checks the return to the caller.
Four continuous-run cases use the same COM bytes on both engines and check
read, write and combined watches against memory and the program exit byte.
The separate `dos-byte-watch-native` selection exercises repeated accesses,
a coincident execution control, the additional stop and checkpoint restore.

## Checkpoint lifetime

Full DOS checkpoints retain the machine's persistent execution and data controls.
The RPC ownership and requested address presentation stay with the original VM.
A restore creates a fresh machine alias and reports the old-to-new ID mapping
in its restored controls. Use `debug.delete_breakpoint(fresh_id)` to remove
that rebound control. Neither ID grants RPC deletion rights after restore.
Entry-only checkpoints continue to require removal of all user controls.
