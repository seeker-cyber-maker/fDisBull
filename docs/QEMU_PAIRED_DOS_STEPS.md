# Paired real-mode DOS stepping

`tests/test_paired_dos_steps_native.py` runs the same authored COM under
DOSBox-X and QEMU DOS in separate serial sessions. A guarded owner can select
this file with pytest `-x`, the standard paired DOS inputs,
`FDISBULL_REQUIRE_QEMU_DOS_OS=1` and `FDISBULL_REQUIRE_PAIRED_DOS_STEPS=1`.
QEMU uses the virtual clock and precise retrace. The test checks each backend
against the program and compares their observations.

Each counted QEMU sequence is compared with successive DOSBox-X
`execution.step` requests by stop kind and IP. The count measures observed
step stops. Both engines also supply fresh registers and RAM at each boundary.
The direct near CALL at 010Bh exercises three routes.

| Route | Required observation |
| --- | --- |
| Into | IP 0120h, SP down two, return word 010Eh |
| Over | Breakpoint at 010Eh, SP restored, AX 1238h, BX 4, data words 246Ch and 0 |
| Over with user breakpoint | The user's ID at 0125h, SP down two, saved return word 010Eh, BX still 3 |

The interrupted route deletes the user breakpoint and explicitly steps through
INC BX and RET. Every route reaches the same return state and then checks the
caller's store and increment at 0112h. This fixture covers neither arbitrary
control flow nor early stops within counted sequences.

QEMU refuses to arm CALL step-over when the two-byte return slot overlaps the
decoded CALL, first callee instruction or fallthrough instruction. The push
could otherwise change observed code before the callee runs. Host tests in
`tests/test_qemu_step_over.py` cover partial overlaps, aliased segments and
adjacent non-overlapping bytes. This check only covers the three decoded sites.

## Stepping over VGA BIOS calls

Use `debug.step(mode="over")` on the original real-mode DOS program at
`CD 10`. The admitted services set mode 13h (AX = 0013h) and query the
current mode (AH = 0Fh). QEMU checks the mapped interrupt and continuation
against the selected source, requires a clear trap flag, checks the six-byte
frame against the DOS allocation and refuses a conflicting return breakpoint.
It accepts an interrupt vector in the option-ROM range C0000h through EFFFFh.
A RAM hook can therefore make this operation unavailable.

The QEMU receipt uses model `real16-dos-video-int10-v1`, kind `interrupt`.
It retains the actual first stop and leaves `instruction_completed` unknown.
For completion, the private return breakpoint must be the only stop, the
caller and stack must match, the vector and code must be unchanged, and the
saved IP, CS and FLAGS must still be present in the frame. A user stop inside
the BIOS interrupts a saved script. Inspect the stop before resuming.

The `public-call-paired` set compares the DOSBox-X public wrapper and QEMU
on a COM program and an EXE with a relocated data segment and separate stack.
It checks the programmed mode and observes the next store independently.
The local QEMU client also checks both calls through `execution.step`.
The native DOSBox-X low-level step command does not dispatch these callbacks
reliably. Use its public wrapper for this comparison.

## Local execution.step projection

The two `test_paired_step_rpc` routes issue the same synchronous
`debug.call("execution.step", {"mode": "into"})` and `{"mode": "over"}`
requests to both engines through the normal and interrupted CALL paths.
The original three routes still exercise counted QEMU stops. The RPC accepts
one mode per request. Counted stepping remains on the direct API.

QEMU delegates once to its bounded step implementation. It reports the
first outcome as `stop_reason.kind` and keeps the complete step receipt in
`native_result`. For CALLs and interrupts, check `step_over_completed` even when the stop
is a breakpoint. Only a single identified user execution breakpoint gets
`stop_reason.breakpoint_id`. Private and shared trap IDs remain in the
native evidence. No asynchronous operation ID is issued.

When the observed bank admits the [real-mode register projection](DOS_QEMU_REGISTER_RPC.md),
`register_projection` is `real16`. The reply adds DOS fields and preserves
the original QEMU snapshot in `native_result`. Otherwise a register-bearing
reply reports `native-only`. Projection never repeats a step or reads a later CPU.
Addresses use the selected vCPU's
linear PC, and the revision tracks cooperative session control. On verified
DOS return the projected registers are null because the helper owns the
observed CPU. The original register observation remains in the native receipt.
The projection makes no claim of instruction retirement or identical register
schemas across engines.
