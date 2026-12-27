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

## Direct jumps and near returns

Choose `step(mode="over")` on the original mapped COM or MZ instruction
when `near_transfer_step_over` is `real16-dos-near-transfer-v1`. This is a
single request with one native step and no private breakpoint. It accepts
unprefixed short and near Jcc, JCXZ, short and near JMP and a plain C3 RET.
The same profile is available to `execution.step` and saved scripts.

Before dispatch, QEMU checks the original instructions at the source and
each possible destination. It predicts the destination from FLAGS or CX.
For C3 it reads the two bytes **at** SS:SP, checks the current allocation
and expects SP to increase by two. A wrapping stack or displacement, a
self-target, overlapping instructions, TF, a prefix, a far transfer,
an indirect jump or an active hook prevents dispatch.

Inspect `before.transfer.expected_ip`, `expected_sp`, `expected_taken`
and the actual CPU in `after`. A verified step requires a plain native
step stop, the predicted PC and stack, unchanged flags and CX, and the same
process, source bytes and address context. A near return also rechecks
the original stack word. A breakpoint at the predicted target keeps its
own ID and leaves `step_over_completed` false. The saved script stops
there. The evidence cannot prove instruction retirement or establish
how the return word originally reached the stack.

In original Snake, JNZ at 0367h falls through to 0369h when no key is
waiting. The following near jump leads to 0413h. The guest restores its
registers and returns from 041Ch to 0050h. With a queued arrow the same
JNZ instead reaches 036Ch before the read. The paired case checks these
positions and the actual stack on both engines. A QEMU-only COM also tests
a saved JCXZ and a near JNZ with and without a user stop at the first
destination.

## Stepping over a backward LOOP

Use `step(mode="over")` or `execution.step` at an unprefixed `E2 rel8`
on a stopped DOS process with `loop_step_over=real16-dos-loop-over-v1`.
A saved script accepts the same request. Use `into` to observe just the
current branch. Step-over runs to one private breakpoint immediately
after the loop. It never automatically continues past another stop.

The backward body must be nonempty. It may contain consecutive instructions
and one direct E8 near CALL. If a CALL is present, other body instructions
must leave SS and SP alone and the return word must be clear of the code.
The adapter checks the mapped body, branch,
fallthrough and optional callee entry before running, then rechecks the
original bytes at the exit. A successful result has `kind=loop`,
`step_over_completed=true`, the original CS, SS and SP and a zero CX.
With an initial CX of one it also checks unchanged FLAGS. An initial zero
wraps on the first decrement. Earlier or shared breakpoints, a data watch,
timeouts and changed observations remain incomplete. Inspect the original
native stop. The receipt verifies the endpoint. It cannot establish how
often the body ran, which path a callee took or instruction retirement.
LOOPE, LOOPNE, forward and self branches and prefixed LOOPs are outside
this profile.

The public DOSBox-X wrapper refuses LOOP step-over. The
[comparison](../tests/test_paired_dos_loop_native.py) preserves that refusal
and uses an explicit breakpoint at the exit. Both engines check an earlier
body stop and normal completion on the same COM. In original Snake the
loop at 064Eh calls the drawing routine again for each remaining cell.
At 0650h, SI has advanced by four and CX is zero. The comparison covers
192 bytes of VGA memory, including three 7 by 7 blocks and their gutters.
The [independent QEMU tests](../tests/test_qemu_dos_loop_native.py) also
cover the saved-script interruption and the wrapping counter.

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

## Stepping over a DOS mouse query

At the original `CD 33` instruction, `debug.step(mode="over")` accepts
the position and buttons query (AX = 0003h) in mode 13h. QEMU verifies
the prepared floppy, CuteMouse 2.1b4 binary, active vector, resident code
and BIOS mode at the stopped instruction and again at the return. It
applies the same source, stack and first-stop checks as the video calls.
The model is `real16-dos-int33-position-v1`. A changed driver or another
service, including reset or positioning, cannot start this operation.
No host mouse movement is sent.

The `mouse-client-paired` check puts the mouse at (300, 80) in the guest
and observes CX, DX and BX before any result is stored. A later stop checks
the guest's six-byte copy. QEMU restores the checkpoint from before the
query on a fresh machine and repeats the observation through the local
client. This check covers a stationary query. Frame-scoped input, clicks
and other driver versions have separate requirements.

## Reading the BIOS tick count

On a stopped original real-mode `CD 1A` with AH = 00h, the QEMU DOS
debugger supports `debug.step(mode="over")` and the corresponding
`execution.step` request. Check for `clock_interrupt_step_over` in the
capabilities. The `real16-dos-int1a-ticks-v1` profile requires the retained
launch vector and the live vector to match F000:FE6E. Setting the clock
and reading the real-time clock calendar are outside this profile.

A complete result requires the owned return breakpoint, original program
and stack, the saved IP and CS, and a return FLAGS word with carry clear
and all other bits preserved. The stopped flags must match this word.
The BIOS tick counter at 0040:006C must be stable across the two stops
and equal the returned CX:DX. AL must report the original midnight flag
(zero or one), and the flag at 0040:0070 must then be zero. Inspect
`before.interrupt.clock`, `after.clock` and `step_over_completed`.
A competing breakpoint or changing counter leaves the observed stop
available without a confirmed clock read. Do not repeat the call to
recover a missed result. Reading the service can consume a pending flag.

The COM check seeds a pending midnight, sets carry, reads the service
twice and stores 1 then 0. It also exercises interruption at BIOS entry.
The original Snake MZ calls the service at 00DCh, returns at 00DEh and
writes DX to `last_tick` at DGROUP:04CCh. The DOSBox-X reference uses
explicit stops around this call because its step wrapper excludes the
service. Each result is checked against its own guest clock.

## Checking for a key without reading it

At a mapped real-mode `CD 16` with AH = 01h, use `debug.step(mode="over")`.
QEMU also accepts `debug.call("execution.step", {"mode": "over"})`. Inspect
`step_over_completed` and the returned ZF before interpreting AX. For an
empty queue ZF is set and AX is unspecified. When ZF is clear, AX contains
the BIOS word the program can read next.

The QEMU profile `real16-dos-int16-status-v1` requires the original
F000:E82E keyboard vector and the conventional BIOS ring from 001Eh up
to 003Eh (exclusive). It admits an empty queue, a printable ASCII key
with an ordinary scan code, or one of the four enhanced arrows at the
head. Resolve scheduled input first. QEMU checks the vector, both
cursors and the head word before and after the stop. The CPU initially
pushes the caller's FLAGS. The BIOS returns ZF in that word, so the
debugger predicts ZF from the original queue and compares both the frame
and the stopped CPU to this prediction. The other flag bits must match.
These observations cover the two boundaries. They cannot establish every
intermediate queue change or prove that IRET executed.

In a completed QEMU poll, `after.keyboard.front_word` is the queued
BIOS word and `after.keyboard.legacy_ax` is the value the legacy service
must return. Both are null when the queue is empty. For a printable key
they agree. For Up, Left, Down and Right, the buffered words are 48E0h,
4BE0h, 50E0h and 4DE0h. The legacy service clears the low byte in AX
while leaving the queued word untouched. Other enhanced keys and
nonprintable controls remain outside this profile.

The paired COM starts each poll with the opposite ZF. After an empty
poll it receives a single K press and release. Both backends must stop
before the guest's conditional jump and return 256Bh on the ready poll.
The COM stores the peeked word, reads the same word with AH = 00h, and
checks that a final poll reports empty before exiting 37. The DOSBox-X
public wrapper observes the return site and stack. The BIOS ring checks
are specific to QEMU.

## Reading exactly one buffered key

At a mapped real-mode `CD 16` with AH = 00h, QEMU's
`keyboard_read_step_over` capability advertises `real16-dos-int16-read-v1`.
It uses the same BIOS and input guards as the status query. The queue must
hold 1–15 supported printable keys or enhanced arrows. The read can
block when empty. An empty ring, unsupported words anywhere in the
occupied slots and unresolved input prevent dispatch.

Call `debug.step(mode="over")`, use the single-request RPC or run a saved
step. Check `step_over_completed` first. At a verified return the BIOS head
has advanced one slot, including 003Ch to 001Eh on wrap. The tail
must stay put. Every unconsumed word must remain in the same order.
Both the saved frame and the live CPU must retain the entry FLAGS. ZF is
not a read result. Compare `after.keyboard.consumed_word` with the original
`before.interrupt.keyboard.front_word` and `after.keyboard.returned_ax` with
its `legacy_ax`. A nonempty queue has a `front_word` and, when at least
two keys are present, a `remaining_words` list in ring order. The final
read leaves `front_word` null and head equal to tail. If another stop
wins or the remaining words change, inspect that stop before continuing.
Repeating the read could consume a different key or wait indefinitely.

The paired COM compares the K result at 0129h. A second COM receives
three timed keystrokes, K, L and K, and stores each peek and read.
DOSBox-X uses explicit guest stops around each read. The QEMU recovery
case saves immediately after the first read, before the store. A fresh
machine resumes the store, reads L through a saved script and then K
without new input. The final poll reports empty. Other independent
cases check wrap with Up followed by K, CF and ZF, interruption at BIOS
entry, an unsupported trailing word and an empty buffer. Original Snake
reads all four arrows at 036Eh and receives their scan codes at 0370h.

## Running without DOSBox-X

The [test sets](DOS_QEMU_PARITY_WORK.json) separate two independent
checks from the paired runs. `dos-interrupt-native` checks VGA return
and interruption on the supplied QEMU and FreeDOS images. It also stops
a saved script at the keyboard BIOS entry and preserves the operator
breakpoint. After explicit resume it saves the queued K. A reopened
project verifies that the new machine reads that word without reinjection.
`mouse-interaction-native` adds the pinned CuteMouse driver, a restored
position query, and popup and target clicks. Neither requires a DOSBox-X
executable. Only the paired sets compare engines.

## Local execution.step projection

The two `test_paired_step_rpc` routes issue the same synchronous
`debug.call("execution.step", {"mode": "into"})` and `{"mode": "over"}`
requests to both engines through the normal and interrupted CALL paths.
The original three routes still exercise counted QEMU stops. The RPC accepts
one mode per request. Counted stepping remains on the direct API.

QEMU delegates once to its bounded step implementation. It reports the
first outcome as `stop_reason.kind` and keeps the complete step receipt in
`native_result`. For transfers, CALLs and interrupts, check `step_over_completed` even when the stop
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
