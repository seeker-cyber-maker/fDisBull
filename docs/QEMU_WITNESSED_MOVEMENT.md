# Witnessed held-key movement on QEMU DOS

`debug-move`, `QemuDOSProcessSession.move` and the `move` saved-script operation
retain the existing movement signature and `fdisbull-movement-result-1` result.
The native adapter supports held keyboard controls, explicit runtime RAM
scalar witnesses, predicate arrival/settling, and progress measured in polls
or guest updates. It requires one owned stopped CPU, the explicit virtual
clock profile and native input scheduling. Availability does not qualify the whole migration surface.

## Controls and observations

The start macro consists of `keyboard.key-down` steps and returns every acquired
lease exactly once. The stop macro consists of `keyboard.key-up` steps and
consumes exactly those leases through typed `$start.outputs.<name>` references.
The macro set, start/stop names and other control arguments must be literal.
Public macro cleanup remains unchanged. The private prospective check admits
only the future leases proven to be returned by that exact start; actual
ownership is checked again when the stop executes.

Each observation uses the existing `runtime_memory` scalar form with a binding,
type, optional byte offset and byte order. Binding admission, immutable witness
bytes, owner/process identities, restore epoch, RAM extent and address-context
checks remain those of the runtime RAM API. A runtime witness does not establish
an allocation, task or source-symbol lifetime. A full restore invalidates old
bindings; callers can establish a fresh independent witness afterward.

The adapter refuses timed press/type controls, source-address `memory`,
register/status/renderer observations, scene/map geometry and coordinate
targets before input.

## Choosing a progress window

Use `progress={"fields": ["position"], "samples": 8}` to count unchanged
polls. If the guest exposes its own update counter, bind it as an independent
RAM observation and choose a frame window instead. For example, the authored
obstacle fixture has a 31-byte binding with the following fields.

```python
observations = {
    "position": {"runtime_memory": {"binding": "move-state", "offset": 4, "type": "u16"}},
    "settled": {"runtime_memory": {"binding": "move-state", "offset": 9, "type": "u8"}},
    "updates": {"runtime_memory": {"binding": "move-state", "offset": 29, "type": "u16"}},
}
progress = {"fields": ["position"], "frames": 2, "frame_field": "updates"}
```

Choose exactly one window, from 1 through 1,000. The frame field must be
distinct from the tracked fields and occupy disjoint bytes, even when two
bindings name the same RAM. Its value must be a nonnegative integer that
never decreases across observations, including release and settling. A reset
or wrap invalidates the observation. After input starts, this failure closes
the owner without further execution. The receipt keeps the offending sample
in `invalid_frame_observation`.

The initial counter starts the window. Each observed change to a tracked
field restarts it at the current counter. Repeated reads of one update
consume poll and clock budgets without advancing the window. A jump counts
its full observed difference. Arrival takes priority over a stall at the
threshold. Otherwise, reaching the window with no observed change gives
`blocked_unknown` and runs the normal release and settlement checks.
Intermediate position changes can go unseen between polls. The caller
supplies the meaning of the counter. No display publication, rendered frame
or engine collision is inferred.

## Execution and stopping

One inherited host deadline and the unchanged owner lock cover admission,
physical controls, observation, cleanup and evidence publication. Known literal
script fields are validated independently before any earlier script effect.
Ordinary outer references may supply observation and budget values; the sole
local exception is the validated stop lease path inside `move.stop.args`, even
when an outer binding is also named `start`.

Newly queued makes and breaks are each armed once with the existing native
input schedule at a declared positive delay of **1 ns**. A bounded native clock
advance owns that attempt. This avoids racing a host QMP send against a fast
virtual cutoff. Arm and dispatch receipts remain evidence of native callbacks;
the declared guest RAM predicates supply the separate observation of progress
and settlement. The adapter neither rearms nor retries an interrupted batch.

`guest_ms` and `cleanup_guest_ms` denote milliseconds of `QEMU_CLOCK_VIRTUAL`.
The result also reports measured nanoseconds and whether native clock coverage
is complete. Polls are stopped observations bracketed by an unchanged native
clock and owner epoch. Poll/evidence/guest budgets remain finite.

Arrival becomes success only after the stop has released the owned leases, the
schedule and Python queue are empty, the declared settle predicate holds, and
the destination remains true. A caller's existing input causes an unchanged
rejection. The first breakpoint, hook, DOS return, uncertain native stop or
incomplete dispatch is retained; the adapter closes its owner without running
cleanup through that stop or fabricating releases. Uncertain failures preserve
their original receipt even if journal cleanup also fails.

### Interrupted script evidence

The script checks a resolved movement timeout before it intersects the
request with the remaining host budget. The value must be an integer
from 1 to 600,000 ms. An invalid value stops the route before the move.

A timeout can carry two separate results. When a lower-level operation
has its own stop report, `result` keeps that report and `movement_result`
keeps the movement history. Otherwise `result` holds the movement itself.
A failed cleanup can also supply `movement_cleanup_error`. Inspect these
fields on the failed step of a saved script or the error returned by
`debug-move`. A missing reply never authorizes another movement.

## Paused application check

The original Snake MZ supplies a paused-state witness and separate counters
for steps, input events and draws. The `application-actions-paired` selection
requests a manual N step through `debug-move`, then a second step through
a saved script. Each move owns a physical key-down and corresponding
key-up. The test waits another 250 guest milliseconds without input before
checking the cells, the empty BIOS queue and the completed draw count.

The result can exceed the inline JSON limit. Read the retained response by
its artifact ID without repeating the move. The test compares the reopened
journal with both movement artifacts and checks the public JSON address
format against the stored script. These counters describe this application
only. They do not certify map geometry or renderer frame boundaries.

### First keyboard interrupt

The paired interruption selection saves a movement script for an
authored COM program and stops at its first keyboard IRQ. Both engines
must preserve the same application stop and end their owners. The test
requires exactly one movement run, zero cleanup guest milliseconds and
no later script steps. QEMU reports the invalidated key lease. The
DOSBox-X reference records the pending input before shutdown. Device
reset during shutdown is separate from an observed guest release.

## Evidence scope

The original authored COM fixture owns IRQ1, records actual make/break bytes, and counts
BIOS timer ticks without video observations. Its position changes only while
the key is held; it reports settlement after two quiet ticks following release.
The paired goal compares those guest facts and neutral ownership on QEMU and
DOSBox, without requiring equal progress after different emulator intervals.
Separate witnesses cover an IRQ breakpoint before cleanup and an existing
caller hold. Tests establish only their executed, source-pinned cases; they do
not promote a campaign or change the default backend.

The additional obstacle variant counts movement updates only while the key
is held. Position advances once and remains fixed as updates continue. The
paired test checks the window against those RAM observations, the recorded
IRQ1 edges and a stopped counter after release, while BIOS ticks continue.
The native test requires one make and one break. Accelerated DOSBox-X
polling can span multiple updates and trigger keyboard repeat. Its control
checks one down and one up command, a contiguous sequence of make codes,
a single final break and no further changes during the quiet interval.
The historical results below cover the original fixture only.

The local execution passed all four native/paired cases on QEMU ELF SHA-256
`71bef609647922544bfca23811caa0c08843a09d6b48c70293ab5ebd6cdb1a40` and DOSBox ELF
`d9236f1178855524a74516eb37cbb636431f9bdec599d9d675e6d69ea6309251`.
All owned processes were reaped. The affected host gate passed 186 cases; two
unselected legacy native tests were skipped. The first native attempt is retained
as failed evidence: it exposed host-QMP delivery racing the virtual cutoff,
which the one-shot native batch composition addresses without retrying input.
