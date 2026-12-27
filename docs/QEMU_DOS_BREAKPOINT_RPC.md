# Local QEMU DOS execution breakpoints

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
or unchanged executable bytes. Task views, watchpoints, one-shot requests and
physical addresses are outside this route.

Create returns the canonical segmented address, kind, once flag and opaque
breakpoint ID. Delete returns that ID and `deleted`. Both include cooperative
session revision fields, the native machine result and a copy of the alias.
Listing retains the QEMU linear address and adds `rpc_address` for these
controls. Delete accepts only an exclusive RPC-created alias from the same
session and DOS epoch. It refuses private, shared, stale and direct-API IDs.
The native mutation is never retried. An uncertain dispatch quarantines and
closes its original machine.

The serial paired gate is `tests/test_qemu_breakpoint_rpc_native.py` with
pytest `-x`, `FDISBULL_REQUIRE_QEMU_CONTROL_RPC=1`,
`FDISBULL_REQUIRE_QEMU_DOS_OS=1` and the paired DOS runtime inputs. It creates
a trap inside the authored COM callee, checks the early stop's ID, registers
and memory, removes the trap and checks the return to the caller.

## Checkpoint lifetime

Portable checkpoints retain the ordinary machine execution breakpoint.
The RPC ownership and segmented presentation stay with the original VM.
A restore creates a fresh machine alias and reports the old-to-new ID mapping
in its restored controls. Use `debug.delete_breakpoint(fresh_id)` to remove
that rebound control. Neither ID grants RPC deletion rights after restore.
Entry-only checkpoints continue to require removal of all user controls.
