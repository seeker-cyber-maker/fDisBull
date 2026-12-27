# A shared stopped DOS debugger client

The [authored COM client](../tests/test_qemu_dos_control_rpc_native.py)
uses the same sequence of local calls on DOSBox-X and a QEMU DOS process. The guest
adds 6 to 3039h in a near CALL and stores the result at DS:0140h. The client
sets an execution breakpoint at the callee's RET, steps over the CALL, checks
the early stop and reads the saved return address 0109h at SS:SP. It removes
the breakpoint, steps through RET and waits for the selected process to exit
with 37. It uses the existing runtime observation consumer to verify the CPU
context and the bytes at a single stop.

| Calls | Supported behavior on QEMU |
| --- | --- |
| `session.status` | Reports the selected DOS process state alongside `machine_state`. The historical `last_stop` describes an observed stop in the current lifetime. |
| `session.stop` | [Explicit owned-machine shutdown](QEMU_EXECUTION_RPC.md#stop-the-owned-dos-machine) on a stopped QEMU DOS session with its current `session_id`. Read the terminal operation through `execution.wait`. |
| `state.save`, `state.load` | [Full project checkpoints](#full-project-checkpoints) for a stopped source-bound DOS process or private workspace. Both calls require the current `session_id`. |
| `state.get_registers`, `state.set_register` | [One observed CPU](DOS_QEMU_REGISTER_RPC.md), including general registers, segment selectors, flags, widths and address context. Use [the public DOS view](DOS_QEMU_REGISTER_RPC.md#public-register-view) to request a project address. The setter edits one full general register with a native expected-value guard and readback. |
| `memory.read`, `memory.write` | [Stopped conventional RAM](QEMU_MEMORY_RPC.md#read-by-guest-address) with explicit segmented, linear or physical addressing. Public reads also support [project addresses](QEMU_MEMORY_RPC.md#read-live-data-by-project-address). Writes compare a prior SHA-256 and verify the native receipt and readback. |
| `breakpoints.create`, `breakpoints.list`, `breakpoints.delete` | [Persistent or one-shot execution breakpoints and persistent one-byte data watches](QEMU_DOS_BREAKPOINT_RPC.md) in the verified real-mode DOS image. The list preserves the native address and adds the original `rpc_address` for owned requests. [Project points](QEMU_DOS_BREAKPOINT_RPC.md#use-a-project-address) can watch a data range. |
| `execution.step` | [One into or over step](QEMU_PAIRED_DOS_STEPS.md). A verified real-mode stop supplies DOS register fields from the step's own snapshot. |
| `execution.continue`, `execution.pause`, `execution.wait` | [One operation pair](QEMU_EXECUTION_RPC.md) with verified asynchronous return. With `breakpoints.async_persistent`, the client also accepts persistent local execution and data controls, including project ranges. |
| `debugger.execute_command`, `debug.output.read` | Fixed stopped queries and ordered output in the current VM. See [diagnostics](#stopped-diagnostics) below. |
| `execution.timing` | [Read the virtual clock](#stopped-guest-time) on a stopped process with the explicit virtual profile. |
| `layers.configure` | [Select project source layers](CODE_LAYERS.md#select-a-qemu-dos-project-stack) by ordered ID, current `session_id` and `expected_generation`. |

The COM client uses nine of these calls. The separate loop comparison in
`test_qemu_execution_rpc_native.py` covers pause. Supply the current
`session_id` for checkpoint, layer and shutdown calls. A register or RAM read requires the same stopped
machine, transports, CPU and process throughout the observation. A pending
run must be reconciled before inspection. Direct `debug.status()` retains
the machine view.
After DOS return, `debug.call("session.status")` can report
`state="exited"` and `machine_state="stopped"` together. The parent's CPU is
outside the selected child's inspection scope. A restore may have no retained
`last_stop` and cannot inherit deletion rights for earlier RPC IDs.

## Evidence levels

### Full project checkpoints

Choose a QEMU DOS launch with a checkpoint tool and the native process
checkpoint extension. Check availability on the stopped session before use.

```python
caps = debug.call('agent.capabilities')
assert 'state.save' in caps['checkpoints']['methods']
saved = debug.call('state.save', dict(session_id=caps['session_id'], name='before-turn.qcow2'))
# After the next observed stop, or in a compatible reopened project session
loaded = debug.call('state.load', dict(session_id=debug.session_id,
                                      artifact=saved['artifact'], sha256=saved['sha256']))
owner = loaded['session_id']
bindings = loaded['native_result']['controls']
```

These local calls use a same-version project artifact. The save accepts an
optional file name and byte limit (`max_bytes`, at most 128 MiB). No path is
accepted. The loader checks the stored bytes even if you omit the optional
SHA-256. Both calls accept `timeout_ms` with a default of 60,000. A save can
persist before its reply fails. Inspect any attached result and the project
artifacts before deciding how to proceed.

Load replaces the stopped VM and rebinds debugger controls. Use the returned
session ID and native control map. Discard old operation IDs, control aliases
and cursors. You can close the restored machine immediately without running
an instruction. A file-aware checkpoint restores the private DOS disk and
open handles. Host files remain untouched. Keep DOSBox-X saves, entry-only
snapshots, owned-machine and LE checkpoints on their respective APIs.

The [native comparison](../tests/test_qemu_dos_checkpoint_rpc_native.py)
checks the same increment and exit on both backends, then reopens the QEMU
project. Separate COM and MZ workspace checks resume a file at byte two and
verify that the next read returns `CD` with the original input path absent.

For direct JSON commands, an error after a full QEMU process checkpoint
was saved or verified during replacement can carry a
`fdisbull-qemu-dos-checkpoint-failure-1` record under `error.result`.
This applies to both state and Anchor Stone spellings. Use `artifact`
and `sha256` to inspect the existing project entry. The effect is
`artifact_persisted` or `replacement_verified`. The `cleanup` value reports
whether close returned or failed. No live owner is confirmed and
`retry_safe` is false.

The [cold JSON comparison](../tests/test_paired_checkpoint_clients_native.py)
saves at two distinct TRACK boundaries. New servers reject the other
engine's artifact before changing state and load the local pair through
the opposite spellings. The program resumes to BX 0x5679 and exits 37.
The DOSBox-X session number is process-local. Compare project task and
capture identities across restarts.

The [Snake checkpoint comparison](../tests/test_paired_snake_checkpoint_rpc_native.py)
places one turn in the original program's queue, then saves the QEMU
workspace with `state.save` and the reference game with its own format.
In a fresh process, QEMU rejects the foreign state before replacing the
owner. After `state.load`, the old session ID is invalid. The restored
game already has five key events and a pending turn. A single N advances
to tick five with the turn applied and the score still one.

The two playfields agree. Compare the complete display separately within
each engine because the pointer and status area can differ. The DOSBox-X
recipient first enters mode 13h and gets a display refresh after restore.
The distinct direct-restore selection checks a recipient still in text
mode. The paired check leaves the source and host directory unchanged.

### Stopped diagnostics

Check `debug.call('agent.capabilities')['diagnostics']` on a stopped, active
single-CPU QEMU DOS process. The only accepted commands are `HELP`, `CPU` and
`PIC`. They list local queries, read the CPU or read the two interrupt
controllers. The engine supplies its own text. The CPU reply also includes
`GDT base=... limit=...` from the same observation for DOS clients. Treat
`parse_status='failed'` as an unparsed reply, even when `accepted` is true.
Use `state.get_registers` when a structured register observation is required.

```python
owner = debug.session_id
cpu = debug.call('debugger.execute_command', dict(session_id=owner, command='CPU'))
cursor = None
while True:
    page = debug.call('debug.output.read', dict(session_id=owner, cursor=cursor, limit=32))
    for row in page['output']:
        print(row['sequence'], row['message'])
    cursor = page['next_cursor']
    if cursor is None:
        break
```

Each successful command appends one `debugger.command` row. Sequence numbers
start at 1. A null cursor starts at the oldest of up to 1,024 retained rows.
`out-N` resumes after N. If N is ahead of the stream or its successor was
evicted, the client sees `CURSOR_EXPIRED`. A positive 32-bit unsigned limit
bounds the row count. A 4 MiB page budget can stop a page early. A null
`next_cursor` indicates the current end. Save the last sequence separately
to follow later output. Keep the session ID with every cursor because a
checkpoint restore creates a fresh owner and restarts numbering.

The [paired cases](../tests/test_qemu_diagnostic_rpc_native.py) compare
retention, rejection and guest exit. An authored COM also checks its 48-byte
GDT at a protected stop, then clears NT before its direct V86 return. It
provides no previous task for a nested return. The native source matcher reads
the monitor directly. The DOSBox matcher consumes the command reply. The
separate `debug-diagnostics` route reads bytes in a QEMU process log. Text
identity, remote clients and general parsed-register compatibility remain open.

### Stopped guest time

Read `debug.call('agent.capabilities')['timing']` first. When `guest_ticks`
is true, `debug.call('execution.timing', dict(session_id=debug.session_id))`
reports `virtual_ns` and the number of whole milliseconds on that clock.
Compare samples only within one `session_id` and `clock_epoch`. Use the
nanoseconds for elapsed time shorter than a millisecond. A restored clock
can have the same value and a different epoch.

This is a stopped observation of `QEMU_CLOCK_VIRTUAL`. A standard or
instruction-only profile cannot supply it. Speed and CPU-cycle fields
are null. Requests containing `fast_forward` are refused even if false.
Use `clock_advance` for an explicit native budget. An earlier guest exit or
debugger stop still ends the operation. The [paired timing case](../tests/test_qemu_dos_timing_rpc_native.py)
compares elapsed time over two ticks observed in the BIOS data area.
Starting tick counts, guest scheduling and host elapsed time can differ.

### Keyboard discovery and queued input

Use `debug.call("agent.capabilities")` on a local QEMU DOS process to read
`input.keyboard_rpc`. The result identifies the session, backend and
`native_capabilities`. It describes this process profile and does not
negotiate a remote DOSBox protocol. The DOSBox-X SDK gets its own
capabilities from the transport when it starts.

The two clients accept the following keyboard request fields. The QEMU
route requires a stopped active child. An optional `session_id` must match
the selected session.

| Method | Request |
| --- | --- |
| `input.keyboard.state` | No method-specific fields |
| `input.keyboard.press` | A physical `key`, optional comma-separated `modifiers`, `hold_ms` and `gap_ms` |
| `input.keyboard.type` | US-layout ASCII `text` of length 1–64 and optional `hold_ms` and `gap_ms` |
| `input.keyboard.down` | A physical `key` and a caller-selected 32-character lowercase hexadecimal `lease` |
| `input.keyboard.up` | The same `lease` |
| `input.keyboard.frame_edges` | A list named `edges` of up to 32 distinct physical keys, each with a boolean `pressed` |

For QEMU, press and type require the matching virtual-clock extensions.
Each timing value is an integer from 1 to 1000 ms and defaults to 40.
Resolve the previous schedule before arming another. A hold uses the same
physical input ledger as the SDK. Its caller-selected name belongs to the
current process epoch. The native token in a direct Python receipt does
not grant a release through the local RPC.

The response distinguishes queue acceptance from guest input. Inspect
`keyboard.pending_events` for pending key edges and `keyboard.owned_keys`
for dispatched makes without a confirmed release. A pending QEMU queue
reports `queued_guest_ms=null` because there is no equivalent DOSBox
countdown. The original native receipt remains under `native_result`.
Observe the guest independently after explicit execution.

The `keyboard-client-paired` test set exercises both the Python SDK and a
shared RPC client. The authored DOS client reads eight BIOS ASCII and scan
code pairs, observes Shift before, during and after a held key, then exits
with code 42. This does not compare typematic repeat, frame-edge scheduling,
layout variants, remote transports or cycle timing.

### Paused keyboard edges

For `input.keyboard.frame_edges`, require that exact method in
`input.keyboard_rpc`. Release prior ordinary holds and finish queued input
first. Inspect `keyboard.frame_keys` and `keyboard.frame_edge_capacity`
through `input.keyboard.state`. The existing QEMU batch owner handles the
device checks and the timeline journal. A reply with
`delivery='hardware_edges_at_paused_boundary'` reports the accepted keys
and remaining capacity. `owned_keys` counts ordinary leases separately.
The guest still needs to run to consume the input.

The [paired test](../tests/test_qemu_frame_keyboard_rpc_native.py) reads
Shift+A from the BIOS and checks refusal of a packet with a valid first key
and a duplicate transition later in the packet. The [QEMU restore cases](../tests/test_qemu_frame_keys_native.py)
save pending device bytes and held keys together. After restore use the
new session ID and inspect held state before releasing those keys. Replaying
the makes would duplicate input. Layouts, typematic timing and rendered
frame equivalence require separate comparisons.

### Input consumption and partial redraw

In the [saved keyboard route](../tests/test_paired_script_key_recovery_native.py),
one script arms Ctrl+A. A later script stops at the first BIOS word.
QEMU allows a passive state check and refuses the next key. The caller
resolves the unsent releases and explicitly releases A and Ctrl.
DOSBox-X completes its queued releases. Trace the two original makes,
the two releases and the eight subsequent events independently in the
guest. Reissuing the original chord would send duplicate input.

The [paired display test](../tests/test_paired_frame_consumption_native.py)
sends Shift+A once and verifies the BIOS word before releasing the keys.
A guest flag holds the application between the top and bottom halves of
its redraw. Passive probes agree with the retained image at each stage.
The first stepped frame can reflect a scanout already in progress, so
compare the entire stable half-painted display and the completed draw
separately. Frame numbers are local to each run.

### Stopped mouse state, motion and buttons

Inspect `debug.call("agent.capabilities")["input"]["mouse_rpc"]` for profile
support. The QEMU path requires a real-mode DOS guest, a managed floppy
image containing the pinned CuteMouse 2.1b4, the virtual clock and precise
retrace. Start the retained video stream and advance to a completed mode 13h
frame. The [driver setup](DOS_DOOM_AUDIO_MOUSE.md) describes the input
identities. A capability entry alone cannot verify driver installation.

```python
state = debug.call("input.mouse.state")
selection = {key: state[key] for key in ("session_id", "mode_id", "frame_id")}
motion = debug.call("input.mouse.move", dict(selection, x=160, y=90))
```

`mouse.x` and `mouse.y` are live driver units. In this 320×200 profile
`mouse.source_pixel` divides the horizontal position by two. Motion takes
source pixels and queues at most four calibrated relative counts per axis.
An existing landing returns `already_at_target`. An out-of-range request
fails before queueing. The client does not advance the machine.

After executing the guest, query again and check the landed position and
buttons. For a press, refresh the selection and call
`input.mouse.button` with `pressed=True` and `button="left"` or `"right"`.
Run the guest and read its button state. Use the fresh selection and
`pressed=False` for release. Run and observe once more. The client can only
release its own dispatched hold in this process epoch. If the guest leaves
the supported video mode, the original press receipt retains the direct
physical release lease under `native_result.lease`.

`mouse.buttons` comes from the stopped driver. The controller reports owned
and pending release masks separately. The driver observation in an enqueue
reply precedes dispatch. The `mouse-client-paired` set compares eight
position and button samples with the guest's own INT33 calls in both
backends. It also tests stale raster, changed vector and unsupported mode
refusals. Other drivers, long moves and timing require separate evidence.

### Coordinate clicks and interrupted holds

The paired client checks call `debug-click`, `debug-click-frame` and
`input.mouse.click`. Pass `delivery="observed-int33"` on QEMU with the
retained session, frame and mode. Both the press and release counters for the
chosen button need room for another event. QEMU checks them before any motion
or marked image capture and again on landing. A popup followed by a named
target requires room for both clicks before the first one starts.

In the mode 13h test, the guest reads pixel (160, 90) as driver coordinates
(320, 90). It reports the button masks 1, 0, 2, 0 and one press and release
for each button. The test also stops at a press, during a 300 ms hold and at
a release. The two clients recover differently.

* DOSBox-X queues a release in guest time. Resume the guest so that release
  can fire. Do not queue a second release.
* On QEMU, inspect the returned phase and ownership. If the next action is
  `release_owned_button`, use the retained lease once, then advance and check
  the guest. An already dispatched release must never be repeated. An early
  hold stop leaves the requested duration unconfirmed.

The client compares observed edges and positions. The engines can reach
those observations on different clocks.

### Process control

The `dos-control-host` test set checks original channel ownership, refuses
stale replies and uses Unicorn to execute the COM instructions in a host
fixture. The transports and DOS return in that fixture are authored peers.
The independent DOSBox-X reference test runs the same client in DOSBox-X.
Only the `dos-control-paired-native` set in
[DOS_QEMU_PARITY_WORK.json](DOS_QEMU_PARITY_WORK.json) compares both
emulators. Use the listed environment, one worker, first failure stop and
the host's VM admission procedure. Check for skipped tests.

The [QEMM and JemmEx tests](DOS_QEMU_VENDOR_GUESTS.md) exercise read-only
`state.get_registers` and `memory.read` with selected V86 and flat protected
stops. V86 permits paragraph addresses. A flat protected stop requires linear
or physical addresses. Single-step-into retains its original register snapshot.
The QEMM process advertises neither register and memory writes nor segmented
source breakpoints. Remote endpoints, general paged and protected address
translation, multi-byte watches through `breakpoints.create`, protected-mode watchpoints,
one-shot data requests and legacy timing remain open.
