# Native Rust-DOS controls

Pass the exact local executable to both commands. The doctor creates
a small DOS program in a temporary directory and writes a JSON receipt
into a fresh output directory. Use a private copy of the mounted folder.
The emulator can write to the mount and a saved state cannot undo disk writes.

```sh
fdisbull doctor --backend rust-dos --executable "$RUST_DOS" \
    --native-extensions --output ./native-doctor
fdisbull debug analysis.fdb --backend rust-dos --executable "$RUST_DOS" \
    --game-dir ./game --deterministic --native-extensions
```

With the JSON interface, set `backend` to `"rust-dos"` and
`native_extensions` to `true` on `debug-launch`. With Python, pass
`native_extensions=True` to `project.debugger`. Both paths are opt-in.
Stock binaries remain usable with this option omitted. A requested
extension session fails before launching the target if it cannot
negotiate any supported controls. An executable name or version alone
does not establish support.

Read `capabilities.native_features` in the launch response. fDisBull
checks each status against the server instance that negotiated the
controls. A replacement process can reuse the same stop sequence.
Checkpoint loads also check the executable digest, launch profile and
opt-in state. A fork of a checkpoint inherits that state.

## Observe a near call on the original DOS program

Start with a disposable game directory. Check the live ready event
for `near_frame_v1` and use `list` on the same controller. A stock or
older Rust-DOS server can still supply the five read-only `call`
methods. Discover them in `builtin_parameters.call.methods`. Those queries do not authorize program execution.

| Question | Controller operation | What to check |
| --- | --- | --- |
| What did this session negotiate? | `call` with `agent.capabilities` | The session's capability map describes the whole backend. Check the controller list separately. |
| Are any keys owned? | `call` with `input.keyboard.state` | Inspect leases. The pending count includes other input. |
| Which guest is paused? | `call` with `session.status` | Match the run and its stop sequence. |
| Which register holds a score or address? | `call` with `state.get_registers` | Use full EIP and ESP on a protected stop. |
| What bytes are there? | `call` with `memory.read` | Use explicit linear or physical RAM and a length of 1 to 4,096 bytes. |
| Which original call ran? | `capture-native-call` | Match the callsite, entry signature, pushed return address and returned stack. |
| Can I repeat that observation? | `invoke-captured-call` | Require the same owner, a successful return and an unmodified, retained capture. |
| Is a known routine safe to call here? | `invoke-native` | Establish the caller and ABI first. The debugger checks the selected signature and restoration. |
| Which of several calls did an action reach? | `native-capture-watch` | Arm up to 16 sites, send the action, inspect status and explicitly finish one hit or cancel. |

This is assisted debugging. A description in `list` means the protocol
is present. Before using any of the four assisted operations, verify a
stable flat 32-bit DOS context, with paging off, 32-bit stack, loaded
data selectors and a near-return convention. Only unprefixed direct
`E8` calls qualify for capture. Use conventional RAM above the BIOS data
area or verified extended RAM below 16 MiB with A20 enabled. A selector
alone does not prove the mapping. The adapter refuses to substitute a
16-bit paragraph address for a protected register.

An observation with `execute=false` stops at the caller and cannot be
replayed. To inspect a watched hit first, finish the watch with
`execute=false` and verify that cleanup removed its breakpoints.
Then ask for `capture-native-call` under a new name at the same site
with `execute=true`. The call runs once. This requires the same live
owner and the unchanged pause. The [continuation test](../../tests/test_z_rust_near_continuation.py)
checks both clocks and the DOSBox-X reference.

If you edit the guest after a watch breakpoint hits, `status` can
show `at_candidate=true` with `candidate_hit=false`. The instruction
address still matches, but the state has changed. Both inspection and
execution refuse that hit before removing any points or publishing
a capture. Use `native-capture-watch` with `op="cancel"`. Reach a fresh
qualified pause before arming another watch.

An executed capture can record up to 32 subsequent ordinary
steps. A capture ticket stays inside one emulator. The 32 most recent
marks survive until the guest changes or a saved state is loaded.
A JSON report alone cannot recreate a ticket. Program transitions,
intervening stops and signature or stack mismatches can invalidate a
request. An unsuccessful request can leave a partial observation.

For a known routine, the caller supplies an exact 8 to 256 byte
signature and a qualified boundary outside the routine. The fork
uses its existing near-call operation. It preserves general registers,
flags and the caller's 4,112-byte stack window. The optional printable
ASCII directory occupies the 16 bytes reserved at the caller's ESP
for this operation. A captured replay uses the original instruction
and its observed stack window, which may be 32 to 16,384 bytes.
Shorter replacement strings must fit the observed buffer, including
the NUL. The first NUL sets the capacity, even if more bytes were
observed. The [Orbit boundary test](../../tests/test_z_rust_near_string_edge.py)
checks that a shorter label can be used in the last eight bytes of
conventional RAM. Confirm that the buffer belongs to the caller and
really designates writable data first.
Use no reentrant routine, live interrupt frame or caller scratch
space needed by another operation. No inserted instruction is needed.

A watch can specify `summary` and a new report path in `output` at arm
or finish. Finish can override the earlier choices. If the file already
exists at finish, the watch keeps its points so another path can be
chosen. A saved route checks the effective output before it starts.
A guest save is refused while a caller is borrowed. A prior checkpoint
remains available for recovery.

A restored caller can coexist with a changed score, display or host
file. The call may also have changed floating-point or device state.
Read an independent result before advancing the next frame. On an
interrupted call check the live stop and retained phase. Never repeat
a request just because its reply was lost. Inspect host files before
recovery. Cancel a watch before restoring a checkpoint. A successful
load retires the previous observations' replay authority. Close the
disposable guest if the previous caller cannot be accounted for.

A watch can finish on a matching instruction at a normal time stop
or after loading a checkpoint and arming there. A foreign breakpoint
or a hook hit still belongs to its own operation. Cancel an unfinished
watch before restoring, including after a failed finish. If cleanup
cannot confirm deletion of an owned breakpoint, close the disposable
guest. A pending deletion must never be repeated on an address that
may already have been reused.

After `sample-contexts` on the ordinary clock, continuing directly into
a watch or invocation requires `ordinary_sample_v1`, `near_frame_v1`
and `near_sample_v1`. Look for a completed sample in protected mode.
The controller keeps only the final verified pause in its live session.
A separate session, an edit, an interrupting breakpoint or an earlier
observation cannot supply that pause. Older builds without this
capability can still sample. Start a separate experiment from an
appropriate entry checkpoint for the call.

Inspect `refusal_receipt` in the invocation's `builtin_parameters`.
With `near_refusal_v1`, the fork can explicitly report that initial
validation failed before it borrowed any caller state. The controller
checks the same paused guest, registers, clock and borrowed ranges.
Only then can it release the pending operation and allow a fresh save.
An ordinary conflict, a lost reply or an unverified stop still needs
recovery. No invocation is repeated automatically.

[The three authored comparisons](../../tests/test_z_rust_near_live.py)
use no game installation. Tally records the value added to a score.
Orbit runs in extended RAM and displays a short label supplied by its
caller. Its bare DOS fixture assumes at least 3 MiB of guest RAM. Both
tests compare the score, instructions and stack on the two debuggers.
Label copies the inert `directory` text into guest RAM. The tests cover
empty, one-byte and 15-byte strings and the refusal of a 16-byte string.
No file operation is involved. All three examples loop in bare protected
mode. After measuring all effects,
the reference run restores its real-mode entry checkpoint for orderly
debugger shutdown. That shutdown does not show a guest process exit.
To run the live checks set `FDISBULL_NATIVE_RUST_DOS_BIN` and
`FDISBULL_DOSBOX` to the intended executables, then use the local test
runner on that file. An absent executable skips its corresponding cases.
The tests also compare assembled outputs when NASM is installed.

## Choose a stop by the question

| Question | Request | Evidence to inspect |
| --- | --- | --- |
| Did the CPU write this word even if the bytes stayed the same? | `debug-breakpoint` with `access="w"`, `length=2`, `view="native"` | `native_data_watch`, `stop_reason.data_access`, `stop.causing_instruction`, `stop.resume_pc` |
| What was read first? | `access="r"` or `"rw"` with the native view | The full overlapping operand, direction, value and order in `hit.transfer`, plus the first read and write and their counts |
| Which bytes changed since the last sample? | `debug-watchpoint` | The ordinary value-change watch may miss same-value stores |
| Do independent predictions agree with each step? | `view="instruction"` | Decoded operands, flags, register and memory readback. Qualified accumulator MOVs add the actual interpreter operand |
| Which iteration stopped the repeat? | `rep-element`, `dosbox-rep` or a requested `rep-boundary` plan | Check `rep_restarts`, `native_restart`, remaining CX and the pending instruction |
| Did the guest execute the layer bytes? | Step or trace with an active execute layer | Inspect each substitution's `native_fetch`, `fetch` and `ram_bytes`. Paused substitutions consume no CPU instruction |
| What did the first counted draw show? | Start the deterministic timeline, then advance it | `sampling`, `draw_observation`, `first_observed` and the checkpoint image can differ after queued input drains |
| Did a static picture refresh? | Advance the deterministic timeline with `sampling="retrace"` | Check `retrace.single`, the previous and current latch records, and `draw_count_advanced`. The same pixels can recur |
| Which exact pixels did the debugger compose at the requested latch? | Advance with `sampling="render"`, then select `first_observed` | Match `completed_render.op`, `latch_seq` and `sha256` to the original frame. Later input can change the checkpoint image |
| Did the owner process actually use fast batches? | Deterministic `debug-run` with `guest_ms` and `fast_forward=true` | `acceleration.method`, `owner_stop_seq`, `batching` and `fast_forward_effective`. Guest clock progress does not measure host throughput |

With `run_data_range_v1`, a default `r`, `w` or `rw` data breakpoint
uses a native range. Keep execution breakpoints and hooks separate.
The following example uses a test COM whose word at project address
`1000:0140` is written twice. Use an address in your own mapped program.

```jsonl
{"id":1,"method":"debug-breakpoint","params":{"run":"RUN","address":"1000:0140","access":"rw","length":2,"view":"native","max_steps":10000}}
{"id":2,"method":"debug-run","params":{"run":"RUN","timeout_ms":10000}}
```

An `instruction_budget` result covers only the reported interval.
A `data_interrupted` stop can leave an unsupported instruction pending.
Read the current PC and the interruption detail before continuing.
Do not repeat a mutating request after a lost acknowledgement. A
confirmed stale precondition permits reuse only at an unchanged stop.

For a first-step data hit, the reported instruction and address must
match the guarded request. A later hit may be at a different site.
For scalar MOV and arithmetic operations, fDisBull checks the full
operand even if the watched range covers only its high byte. Repeated
string operations have separate rules because one iteration can write
a byte read by another.

During frame sampling, an explicit pause keeps its native reason.
When the client asks for a pause because its wait expired, the returned
status includes `client_wait_timed_out=true`. The journal retains the
original reason. A changed journal entry during screenshot capture
invalidates the observation even if the draw count stayed the same.

## Portable checkpoint actions

After a player checkpoint save or restore, call `debug-text-observe`
again before acting. Use the target and context token from that same
observation. DOSBox-X can change the stopped revision even on save.
When comparing an edit across backends, use a RAM layer or derive a
state fork. Rust-DOS also supports guarded direct memory and register
edits in a paused guest. Those direct edits are diagnostic assistance.

## Compare the same saved operations

Run `python3 -m pytest -q -ra tests/test_rust_dos_script_*.py` with
`FDISBULL_DOSBOX` pointing to the DOSBox-X layers executable and
`RUST_DOS_BIN` pointing to a stock Rust-DOS executable. Set
`FDISBULL_NATIVE_RUST_DOS_BIN` to a separately built fork to exercise
the extension paths. Each missing executable skips its own tests.
Both Rust-DOS profiles run in real mode and V86.

The programs in these tests are authored fixtures. Check the BIOS words,
application press count, stored bytes, CPU position and restored state.
A press can produce the same logical action at different pixel coordinates.
An equal program counter can refer to a pending fetch or a completed step.
After an experiment restore, read the active breakpoint controls again.
DOSBox-X may recreate a breakpoint with a new identifier. The test checks
its parameters and runs the guest to the restored stop.

For held-key movement, use the [start macro's declared key-down
output](../../docs/SEMANTIC_INPUT_MACROS.md#bounded-movement) as the stop
macro's input lease. A saved route must release the key before reporting
arrival. Inspect `cleanup.settled` and `keyboard.state` in the same run.

## What the fork observes

* **`run_data_range_v1`** watches one range of 1–256 bytes in unpaged
  conventional DOS RAM above the BIOS data area. A request covers at
  most 10,000 eligible interpreter dispatches. The CPU records actual
  checked byte, word and dword operands during the handler. Instruction
  fetch, debugger reads and DMA are outside that observation. Values
  describe individual transfers. Before and after bytes describe the
  whole handler. A repeated copy can affect an operand more than once.
  A watch that overlaps a single byte still reports the entire operand.
* **`run_data_multi_v1`** allows up to 32 ranges under one shared
  instruction budget. A single pause reports all matching points in
  registration order. Compare `breakpoint_ids`, `matched_operand_indices`
  and `native_data_watch.matches`. Transfer order is relative to each
  range. The first registered matching point identifies the primary stop.
* **`run_data_addr32_v1`** adds selected 32-bit effective addresses
  within ordinary DOS segments. A scaled index is eligible only when
  the complete operand fits conventional memory. Stack segment loads
  and privileged instructions remain boundaries.
* **`run_data_far16_v1`** admits ordinary 16:16 far calls, jumps,
  returns and pointer loads into DS, ES, FS or GS. An indirect call
  can read two pointer words and write two stack words. Watch the
  individual words as separate ranges to retain all four transfers.
  The first pointer read can be the selector. Use the recorded
  addresses and values to identify the words. Calls into services
  and stack frames that cross the segment boundary are excluded.
* **`run_data_rep_group_v1`** adds an iteration limit to qualified
  16-bit string operations. Count exhaustion and the comparison result
  take precedence. An early group returns to the same IP with the real
  remaining CX. The adapter checks both the registers and the affected
  bytes. Grouping changes time accounting and interrupt opportunities.
  A DOSBox-X run can end its CPU slice earlier than a requested group.
* **`run_data_index32_v1`** admits 67h string operations with ESI,
  EDI and ECX. At most 4096 elements can be requested. The complete
  potential span must fit ordinary DOS memory and the segment. A
  zero count consumes neither index. When native groups are also
  available, use the REP views to stop partway through a disjoint
  transfer. Indexed groups cannot fall back to editing CX or IP.
* **`step_data_moffs_v1`** observes an isolated, unprefixed
  `A0`–`A3` transfer to or from AL or AX through DS. Other checked
  instructions can still use the ordinary instruction view.
* **`step_fetch_accumulator_v1`**, **`step_fetch_mov_imm_v1`** and
  **`step_fetch_integer_v1`** replace a single eligible fetch. The RAM
  bytes remain available to data reads. Coverage includes NOP, selected
  MOV loads, register immediates, 16-bit INC and DEC, short branches
  and loops. A native fetch needs an isolated stop. The adapter can
  use a checked paused substitution when the instruction is ineligible
  before dispatch. Native and paused steps have separate counts.
* **`step_fetch_alu_imm_v1`** adds unprefixed ADD, SUB and CMP of an
  immediate byte with AL or an immediate word with AX. Both sides check
  the arithmetic flags. CMP preserves the accumulator.
* **`step_fetch_reg_v1`** adds two-byte MOV, ADD, SUB and CMP between
  byte or word registers. Both operands come from the original state
  even when their high and low bytes belong to the same register.
* **`step_fetch_carry_v1`** adds ADC and SBB using the incoming carry.
  **`step_fetch_logic_v1`** adds AND, OR, XOR and TEST. TEST preserves
  both operands. AF is architecturally undefined for these logical
  instructions. The fork's interpreter clears it. A paused substitution
  preserves it. The adapter checks the selected behavior and reports
  `undefined_eflags_mask=16` for comparisons across backends.
  Each feature requires `step_fetch_accumulator_v1` and independently
  enables unprefixed byte or word register pairs (ModR/M mode 3) and
  AL or AX immediates using the dedicated accumulator opcodes.
  Check `capabilities.instruction_breakpoints.layered.register_direct`
  and `accumulator_immediate` for the negotiated instruction lists.
* **`step_fetch_store_v1`** adds guarded, unprefixed AL and AX stores
  through DS. The server checks the exact destination, old bytes and
  expected new bytes before executing a replacement. Writes overlapping
  the guarded instruction are ineligible. Check `fetch.data` for the
  actual interpreter transfer even if the destination stayed unchanged.
* **`next_draw`** stops a deterministic run after the draw counter
  advances or a deadline or another stop wins. A skipped counter
  value cannot reconstruct a missing image. The observation is a
  paused CPU state. Exact renderer and input delivery timing remain
  outside the guarantee.
* **`next_retrace_v1`** supports explicit `sampling="retrace"` on
  `debug-frame-advance` and `debug-timeline-advance`. It stops at a
  timed VGA latch even on a static picture. In `retrace.to`, compare
  the timing-derived `edge_ns` with the observed `observed_ns` and
  the paused capture time. A load resets the latch sequence. Only the
  next observed single edge counts. A renderer callback, host present
  and the instant a pixel changed remain separate observations.
* **`next_render_v1`** adds explicit `sampling="render"`. At a single
  timed VGA latch the debugger requests and freezes a front-end
  composition, even if the pixels remain unchanged. The adapter reads
  the matching RGB24 image and verifies its digest. The operation and
  paused state must both match. A later rewind can return the retained
  image as a historical reference. It cannot revive a live render
  request. The capture does not establish when the host displayed the
  image or whether an unrequested frame would have been rendered.
* **`frame_tap_v1`** records paired plain key edges for timeline input
  with retrace sampling. If the controller is ready, the key goes down
  when the resume starts. The release uses a later guest tick. Inspect
  `inputs[].frame_edges` and `frame_input_verified` at the checkpoint.
  Each edge records the control operation and guest time of controller
  insertion. Use an independent RAM or program observation to establish
  that the DOS application consumed the key.
* **`kbc_delivery_v1`** keeps a pending keyboard byte and its delivery
  deadline across native checkpoint loads. Compare `kbc.held`,
  `kbc.queue` and `kbc.release_at_ticks` at each pause. Under native
  opt-in, `keyboard_delivery_readback="matched"` on load confirms that
  the visible controller state agrees with the saved digest.
  `keyboard_delivery_format="fdisbull-rust-dos-keyboard-2"` also checks
  the master PIC vector base, IRQ1 request, mask and in-service bits, and
  `keyboard_buffer` (the count of translated keys outside the BIOS ring).
  Earlier `fdisbull-rust-dos-keyboard-1` bindings check only the visible
  controller state. Neither readback verifies the contents of the BIOS
  ring or a future application read. Older Rust-DOS states lack the
  delivery deadline. The fork refills an empty output buffer immediately
  on a legacy load and hands a new interrupt request to the PIC. It
  cannot reconstruct the original pause timing from these fields.
* **`deterministic_fast_resume`** runs the current owner to a bounded
  guest deadline. Inspect the owner's activated and released batch
  counts and external batches. The stock profile worker has its own
  transfer receipts and eligibility rules.

The custom binary is supplied separately. For the optional live test
suite, set `FDISBULL_NATIVE_RUST_DOS_BIN` to that executable,
`RUST_DOS_BIN` to a stock executable and `FDISBULL_DOSBOX` to the
reference debugger. See the [paired range tests](../../tests/test_rust_dos_native_range_comparison.py)
and [native restart tests](../../tests/test_rust_dos_native_rep.py).
