# Publish the CPU stop after acknowledgement

This optional QEMU 10.0.13 change addresses a timing window at the DOS entry
breakpoint. It applies to the existing fDisBull producer that supplies
[stopped event delivery](../qemu-pending-events/README.md).

## Problem and scope

On a guest breakpoint, `cpu_handle_guest_debug` sets `stopped` on the vCPU.
The main thread then calls `cpu_pause`, which can still set `stop` and wake
the CPU thread. The ordinary pause loop accepts `stopped` alone. This permits
a debugger notification while the new stop request remains outstanding.
A monitor client can reach the first event read during that window. The
native monitor correctly requires both a stopped CPU and a clear request.

The patch waits inside the existing pause loop on a running-to-debug
transition only when the single created CPU is already stopped, remains
attached and runs on another thread under single-thread TCG with a precise
instruction clock and no replay. The CPU thread clears its own request and
broadcasts on the existing pause condition. The replay mutex stays released
during this wait. Other callers of `pause_all_vcpus` keep their prior behavior.

The pending-event checks, event batch, GDB reply, clock setup and host
deadline remain unchanged. An unresolved stop or controller refusal still
fails the launch. No new polling or retry occurs.

## Apply and check

On a private source copy, compare `system/cpus.c` to the **before** digest
in [the manifest](source-manifest.json). From that tree, set `delta` to the
absolute path of this package, then run

```sh
git apply --check "$delta/qemu-10.0.13-debug-stop-ack.patch"
git apply "$delta/qemu-10.0.13-debug-stop-ack.patch"
shasum -a 256 system/cpus.c
```

Require the **after** digest and rebuild the same QEMU configuration. Keep
current clients and saved states with their original producer. Select the
new executable explicitly. There is no default switch.

Use the `debug-stop-native` set in
[the work plan](../../docs/DOS_QEMU_PARITY_WORK.json) with the standard DOS
inputs and the selected executable. Each of three fresh COM runs checks the
first JSON status against its one real event batch, checks entry registers,
and exits through DOS with code 37. This exercises virtual, instruction and
standard clocks. The standard clock remains a regression control. Run the
associated host and control tests as well.

The ordinary test can pass in the presence of a race. See
[the controlled comparison](../../docs/QEMU_PENDING_EVENTS.md#debug-stop-publication)
for the timing experiment and its limits. Its instrumentation and artificial
scheduling delay are absent from this patch.
