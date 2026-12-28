# Temporal code layers — 0.11.0

This page describes the **DOSBox layers backend**. Version 0.13.0 also supports PE64 RAM/execution layers through Wine/QEMU; see [PE64 usage and limits](WINE_DEBUGGER.md#pe64-watches-layers-and-native-states-0130). PE execution layers relocate instructions into a private guest allocation and single-step them. The DOS zero-additional-guest-RAM guarantee, virtual caves, segmented addresses and breakpoint action hooks below do not apply to PE64.

## Select a QEMU DOS project stack

The local `layers.configure` request selects existing source layers from
one project version. At a stopped DOS child, list the project definitions
with `project.debug_layers()`. Confirm that the desired IDs belong to this
version. Check the current session **before** reading the active stack.

```python
caps = debug.call('agent.capabilities')
assert 'layers.configure' in caps['layers']['methods']
before = debug.layers()
changed = debug.call('layers.configure', dict(
    session_id=caps['session_id'], expected_generation=before['generation'],
    active=[data_layer_id, first_overlay_id, second_overlay_id]))
assert changed['generation'] == before['generation'] + 1
assert changed['guest_instructions_during_transition'] == 0
```

Use up to 64 unique IDs. Within each view the last covering definition wins.
The request always checks original bytes, stops on conflicts and rereads the
new native generation. An empty list clears a source stack. Direct backing
definitions, raw byte ranges, task-private layers and a mixed active stack
require the native SDK. On restore, read the new session ID and generation.
A number may recur in a different machine. On interrupted readback inspect
the error's result and the project's `layer-transition` events before deciding
how to proceed. Repeating an accepted change advances the generation again.

The [native JSON checks](../tests/test_qemu_layer_commands_native.py) run
two small FreeDOS programs. The first takes a short or near conditional
branch twice. It checks the fetched instruction and ordinary RAM on the
first pass, disables the layer and repeats with the original instruction.
The second program reserves a counter slot. A hook activates the layer
once, then the client deletes the hook. The guest increments the counter,
returns to its own store instruction and exits normally. Both programs
finish with empty layer and hook lists and unchanged source files.

The [paired COM test](../tests/test_qemu_dos_layer_rpc_native.py) compares
the guest's instruction operand with a normal read of the same bytes. It
checks the original values, a data layer, two overlay orders, a cleared stack
and QEMU continuation from a checkpoint. DOSBox-X uses its layers build and
its own SDK. Its initial host cache may predate the first native observation.

## Native QEMU backing layers

The optional [native layer extension](../native/qemu-layers/README.md) enables
the QEMU layer stack for an owned, stopped TCG machine with one vCPU. Portable
COM/MZ definitions use their project addresses and the verified unpaged DOS
module mapping. A runtime definition created with `space='linear'` resolves
its physical backing when it is created. The layer remains on that backing
within the same run and epoch. If the guest remaps the window from A to B and
back to A, the layer is visible again at A. A `space='physical'` definition
names the backing directly.

RAM transitions validate all expected bytes before writing. Fetch overlays
change the bytes translated by TCG while ordinary RAM reads use the underlying
bytes. `debug.code(..., view='execute')` checks the native fetch view against
the active stack. Captures use the `qemu-code-snapshot` artifact kind. Static
promotion still requires a qualified source provenance path. The
[native DOS checkpoint extension](DOS_QEMU_MIGRATION.md#save-a-dos-process-and-restore-in-another-session)
preserves active layers and hooks across a new session in the same project.
A layered COM/MZ program that exits or
becomes resident closes its owned machine because DOS can release or reuse
the underlying allocation.

On the split-RAM QEMU-DOS profile, the [physical64 extension](../native/qemu-high-execute/README.md)
also accepts execute layers for high-backed PAE or PSE-36 code. Create the
layer at a stopped guest **linear** address. The checked page walk binds it to
the physical backing at creation. Read the same linear address with
`capture_code(..., space='linear', view='ram')` and `view='execute'` to compare
the original bytes with TCG's fetch view. The execute artifact records the
native binary, layer generation and override count. For active layers these
are runtime observations. Offline source promotion requires a separate
unlayered capture. High-address RAM layer writes remain unsupported.

Use `debug.hook` with a source address or a linear machine address. The
QEMU debugger dispatches only an identified owned breakpoint or watchpoint.
The actions can replace the layer stack, apply checked registers or redirect
within a verified real-mode DOS source mapping. A repeat execution hook
steps past its breakpoint within the same host deadline. The existing
`stop_on_hook` option returns the action receipt at the stop.

The remainder of this page covers the established DOSBox interface.

Code layers are immutable, version-bound experiment definitions with an ordered active stack in each live debugger session. They preserve original static bytes. Runtime captures and the event timeline record when a view changed, which definitions were active, and which bytes the CPU could fetch. This supports self-modifying code investigations and reversible theories without promoting runtime observations into static instruction facts.

Two layer kinds have different visibility:

| Kind | Guest data reads, including checksums | CPU instruction fetch | Disabling |
| --- | --- | --- | --- |
| `ram` | Composed patched RAM | Composed patched RAM, with execution overlays above it | Restore guarded original bytes |
| `execute` | Underlying RAM | Alternate bytes held in the emulator | Remove the fetch overlay; RAM stays intact |

RAM layers compose in their stack order, then execution layers compose above that physical view in their own stack order. The last layer covering a byte wins within its view. All definitions covering the same address must agree on the unpatched base bytes. An expected-byte mismatch rejects the transition. A complete stack switch preflights all RAM writes and execution guards on the emulation thread before changing either view; no guest instruction runs during the transition.

An execution overlay has **zero additional guest RAM or disk bytes**. It requires neither an INT3 patch nor a trampoline in guest RAM. It has host-side lookup/guard costs. Breakpoint actions currently pause and dispatch through the foreground Python owner, adding RPC latency. Redirected paths, virtual cave instructions, and changed branch outcomes can alter guest cycles and program state. This is not a zero-time or undetectability guarantee.

## Save definitions and switch views

Use the layers backend described in [the backend build instructions](../experimental/dosbox-x/layers/README.md). The 0.10.0 backend lacks the fetch overlay capability and is refused when activation is requested. Existing unlayered debugging remains available with that backend.

The following addresses and bytes illustrate the authored test fixture; obtain the actual expected bytes from your own live program:

```python
layer = project.debug_layer(
    "try a different immediate",
    kind="execute",
    patches=[{"address": "1000:0003",
              "expected_hex": "1111", "data_hex": "2222"}],
)
debug.layers([layer["layer"]])
debug.memory("1000:0003", length=2)          # physical RAM: 1111
debug.code("1000:0002", length=3)            # effective instruction: mov ax,2222h
debug.code("1000:0002", length=3, view="ram") # physical instruction bytes: B8 11 11
debug.layer_enable(layer["layer"], enabled=False)
```

`project.debug_layers()` lists definitions; `project.debug_layer_info(ID)` verifies and reads one. Definitions are immutable: save a new layer to revise a theory. `debug.layers()` inspects the active order; `debug.layers([ID_B, ID_A])` reorders it. `debug.layer_patch(name, address, expected_hex=..., data_hex=..., kind="ram"|"execute", activate=True)` is the create-and-enable convenience operation. Activation failure preserves the previous stack; the new immutable definition can still be inspected.

Definitions use project addresses in the selected MZ load context. The session translates them into runtime addresses. Patches must fit a mapped DOS allocation, cannot resize memory, and must translate to conventional RAM below `0xa0000`. Limits are 64 KiB per layer, 64 patches per definition, 256 saved definitions per static version, and 64 active layers with at most 256 patches and 64 KiB of touched bytes per transition.

Interpreter-managed resources copied into a separate runtime heap are not
currently eligible for public persistent layers merely because they remain in
conventional RAM. The mapped-allocation check intentionally rejects them rather
than treating one observed heap address as static project authority. The
[PQ1 runtime-resource finding](PQ1_RUNTIME_RESOURCE_LAYER_FINDING.md) records a
concrete 0.18.0 reproduction, exact tested binary identities, a bounded guarded
backend proof and acceptance requirements for a future resolver-backed resource
authority.

Execution breakpoints keep their existing default: `view="static"` requires analyzed, relocated-byte-verified original instructions. `debug.breakpoint(address, view="execute")` explicitly binds to a decoded live instruction view, including a layer or self-modified instruction. Its receipt distinguishes runtime byte verification from static byte verification. It does not add an instruction to static analysis.

## Branch theories and virtual code caves

`debug.branch(name, address, mode="invert"|"taken"|"fallthrough", activate=True)` creates an execution layer for an observed, unprefixed 16-bit short or near Jcc. Inversion changes the condition. Forced fallthrough uses NOPs. A forced near jump adjusts the displacement and retains the original byte span. Unsupported instructions are rejected instead of being guessed.

`debug.cave(name, address=..., code_hex=..., return_to=..., activate=False)` creates fetch-only code at an explicit mapped address and appends a normalized far jump back to the runtime return address. For runtime linear target `L`, the return is:

```python
b"\xEA" + struct.pack("<HH", L & 0xF, L >> 4)
```

The immediate is offset first, segment second, both little-endian. The helper never encodes the flat address's low word as the segment-relative offset. A virtual cave reserves no guest RAM, but normal execution entering its enabled address range will also see its code. Choose that address deliberately; virtual placement does not prove the range is unused.

## Breakpoint actions

```python
cave = debug.cave("test return", address="1000:0100",
                  code_hex="b8efbe", return_to="1000:0009")
hook = debug.hook("1000:0002", actions=[
    {"op": "layers", "layers": [cave["layer"]]},
    {"op": "redirect", "address": "1000:0100"},
])
result = debug.run(timeout_ms=3000, fast_forward=True)
```

The hook owns native byte-free breakpoints. On a hit, the Python owner records the stop, applies the declarative actions while paused, and continues within the original run budget. No arbitrary Python or shell runs from an action. Available actions replace the layer stack, redirect CS:IP to a project address, or apply checked register edits using the same expected/value format as native state editing. A redirect uses normalized runtime CS:IP and verifies the resulting linear address.

Execution hooks use the live execution view. Data hooks can use `access="r"|"w"|"rw"` and `length`; they inherit the backend's post-instruction access-watch semantics. `once=True` is the default. With `once=False`, specify `max_hits` (1..1000); a hook is removed when its hit bound is reached. There are at most 16 actions per hook. `debug.hooks()` lists active controls; `debug.delete_hook(ID)` removes their owned breakpoints. A failed multi-action hook is recorded and closes the emulator; it is never silently resumed after a partial change.

`run()` reports each dispatch in `hook_hits`. Hook dispatch is paused RPC work, not an in-core JIT callback. A guest-time target and host timeout remain separate, and the host run budget includes dispatch time. Already dispatched RPCs retain their own RPC deadline.

## Guest software checking its own code

The integrity-check use case means the **guest program reading its own instruction bytes to detect patches**. An `execute` layer leaves those data reads on underlying RAM even while instruction fetches use alternate bytes. This was verified with a real guest CRC loop over its own code; it is not a host checksum of fDisBull or its packages.

A `ram` layer is visible to that self-check while enabled. For a known integrity routine, install an execution hook **before its first code read** to remove the experimental layer, and a second at the successful check's exit to restore it. For example, with addresses discovered from your own trace:

```python
before = debug.layers()["active"]
during_check = [identifier for identifier in before if identifier != experiment_id]
debug.hook(check_entry, actions=[{"op": "layers", "layers": during_check}])
debug.hook(check_exit, actions=[{"op": "layers", "layers": before}])
debug.run(timeout_ms=5000, fast_forward=True)
```

This restores original patched bytes during the check and re-enables the experiment afterward, while preserving the saved stack order. Include any other overlapping layers that must be suspended in `during_check`. A read watchpoint is useful for finding the check, but access watches stop after the instruction: they cannot undo the value already read. Hooks do not automatically identify integrity routines. The authored acceptance program actually branches to failure with the RAM layer active, then passes with the two hooks and executes the re-enabled patched instruction.

For repeated checks, arm both hooks with `once=False` and an explicit `max_hits`; the default is one dispatch. Inspect `hook_hits`, `hooks()` and the event timeline for exhausted controls. Disabling a RAM layer still honors changed-byte conflict guards. These mechanisms do not guarantee arbitrary self-checking software is undetectably patched or that modified timing/state will be accepted.

## Self-modification, snapshots, and temporal evidence

Fresh authored DOS and Wine/QEMU acceptance, including relocated self-writes,
same-value stores, explicit rebasing and whole-VM restore, is recorded in
[self-modifying-code verification](VERIFICATION-SMC-LAYERS-2026-11-13.md).

Execution layers retain guards on underlying RAM. Before decoding, the normal core checks overlay guards in the next 15-byte instruction window. A changed guard stops with `outcome="layer_conflict"` before executing that window. Because this covers the maximum architectural instruction length, a nearby guarded byte can cause a conservative stop slightly before the modified instruction. Device/DMA and protected-mode execution are outside this profile.

Inspect both views, then use `debug.capture_code(address, length=..., view="ram"|"execute")` to save a `code-snapshot` artifact. These runtime disassemblies retain bytes, hashes, view, generation, and active IDs. Static instructions and versions remain untouched. Disable the stale execution layer, capture the changed RAM, and create a new guarded definition if you want to rebase the theory.

Disabling a RAM patch refuses to overwrite bytes that differ from its last applied values. After inspecting them, `debug.layers([], conflict="keep_changed")` explicitly clears the stack while retaining those differing bytes and restoring unchanged patched bytes. The event records the preserved differences. This comparison does not establish the cause of a change or detect a same-value write; use a data watch when that distinction matters.

Native checkpoints retain the active layer IDs and RAM-layer restoration information in project metadata. Loading in a compatible fresh session restores the two byte views as well as machine state. The backend executable's identity must match exactly; 0.10.0 checkpoints are not automatically portable to the new layers binary. Existing breakpoint/hook controls remain session-owned, and restoring a checkpoint does not reset their hit counts or recreate deleted hooks. Re-arm them explicitly for another trial.

Traces from the layers backend carry per-event `ram_bytes`, `execution_bytes`, and a native layer generation. fDisBull decodes the effective bytes for the primary `instruction` field and preserves the backend RAM disassembly as `native_instruction`. Raw backend consumers must honor `native_instruction_view="ram"` and the explicit effective byte stream. A bounded trace may stop on a hook, conflict, breakpoint, or timeout; completeness remains explicit.

`project.debug_events(run, after=0, limit=1000)` reads persisted transitions, hook events, captures and run outcomes after restart. This is an event/snapshot history, not automatic instruction-by-instruction rewind.

A code snapshot decodes observed bytes into its own runtime artifact. Version 0.16.0 adds [explicit offline promotion](RUNTIME_CODE.md) into a preserved temporal child with fresh traversal, xrefs, CFG and visible byte provenance. Capturing alone still does not change static analysis or prove execution. Promotion retains raw observations and earlier facts; it does not reconstruct a patched disk image. An automatic self-modification discovery loop remains future work.

## JSON and scripts

Offline methods are `debug-layer`, `debug-layer-info`, `debug-layers`, and `debug-events`. Live methods are `debug-layer-stack`, `debug-layer-enable`, `debug-layer-patch`, `debug-code`, `debug-capture-code`, `debug-branch`, `debug-cave`, `debug-hook`, `debug-hooks`, and `debug-delete-hook`. All are listed by `methods` and accepted by the existing JSON request/foreground server interfaces.

Bounded routes additionally support `layer-stack`, `layer-enable`, `layer-patch`, `code`, `capture-code`, `branch`, `cave`, `hook`, `hooks`, and `delete-hook`. Their fields match the Python methods, and named results/assertions work as before. Layer definitions and artifacts may contain original or experimental program bytes: keep byte-retaining project databases and native states local.
