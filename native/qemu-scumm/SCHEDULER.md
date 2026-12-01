# Early SCUMM script-slot scheduler model

Portable C scheduling component for the early SCUMM integration. The generic callback scheduler remains separate from native execution. The opt-in single-root adapter below and [multi-global pilot](MULTIGLOBAL.md) provide bounded native v2 scheduling; neither claims full SCUMM script semantics.

Provides bounded script slots, explicit global/room/object ownership, first-free slot allocation, immediate execution callback on `start`, ascending slot-order cycle callbacks, yield/wake, return/stop, chain, bounded nested-call context push/pop, and room teardown that stops room/object-owned slots while preserving global slots. Each callback receives an instruction budget; it is responsible for executing the actual script interpreter and returning CONTINUE, YIELD, RETURN or FAULT. Nested calls save/restore script ID, PC and locals, but not game-specific interpreter internals or resource state.

Slot capacity is caller-configured up to 64; this is a safety bound, not a claim about every original game's exact slot count. Local variable capacity is bounded to 32. Event journal overflow drops new events and increments a loss counter. Room scope requires the slot's room ID to match the current room at start. Object scope is removed with its owning room in this first model.

Compile and test:

```sh
cc -std=c11 -Wall -Wextra -Werror -pedantic -O2 scheduler.c test_scheduler.c -o test_scheduler
./test_scheduler
cc -std=c11 -Wall -Wextra -Werror -pedantic -fsanitize=address,undefined -fno-omit-frame-pointer -g scheduler.c test_scheduler.c -o test_scheduler_san
./test_scheduler_san
```

Before extending native scheduling, compare exact v2 rules against the selected game/reference: slot allocation, slot reuse, priority/ascending order, nested runScript behavior, delay and actor waits, stop/chain semantics, room/global ownership and error unwinding. This model is a foundation and test oracle, not a qualified emulator scheduler.

The earlier recovered executor passed a standalone strict-warning compile; its
QEMU configure attempt could not resolve GLib and Pixman development metadata.
Those earlier checks did not qualify game scheduling.

## Opt-in native single root

`scumm-test,version=2,resource-manifest=...,root-slot=on` enables one global
root slot bound to the admitted script and code identity. Raw and existing
isolated profiles retain their prior behavior. This deliberately does not
schedule children, room scripts, timers, or multiple slots. At a stopped CPU,
setting `scumm-root-pass=true` starts one explicit scheduler pass; `cont` then
executes real TCG bytecode until a yield, terminal boundary, budget stop, or
external pause. A yield saves the next PC and leaves the root runnable for a
later pass. A second `cont` without another pass cannot execute the next
instruction. A budget stop or external pause keeps the current pass active;
`cont` resumes it without inventing a new pass. Return, fault, and blocked
operations stop the slot. `scumm-root-json` is a read-only stopped snapshot of
slot, pass count, PC, retirement, and source identities. CPU state remains the
source of fault and blocked details. Both restart and system reset reconstruct
the root slot and clear its pass count. Observation clear is independent of
scheduler state.

This is an explicit bounded host scheduling contract informed by the pinned
reference, not an assertion that a pass is a complete original game frame. The
existing generic scheduler callback and explicit wake API remain unchanged.
