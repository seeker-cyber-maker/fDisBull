# Temporal runtime code interpretations

Version 0.16.0 adds an explicit bridge from a runtime byte observation to the
persistent analyzer. Capturing code remains an observation; it does not change
existing disassembly or prove that the CPU executed the captured bytes.

```python
# Within an original-version DOS or custom PE64 debugger session:
capture = debug.capture_code("334b:0c9e", cs=0x334b, length=8, view="execute")
# Close the emulator, or reopen the project later:
child = project.debug_promote_code(capture["artifact"], max_instructions=64)
version = child["version"]
view = project.disassembly("334b:0c9e", cs=0x334b, version=version)
project.runtime_version_info(version)
```

PE64 uses flat project addresses and omits `cs`. Promotion supports real-mode
COM/MZ and x86-64 PE, requires an executable mapped span, and verifies the capture's
source/version, run, mapping, CPU mode, byte hash and immutable active-layer
identities. Earlier captures without the qualified identity must be recaptured.

For a selected FreeDOS COM or MZ process on QEMU, use a project address and
`space="source"` with `debug-code` or `debug-capture-code`. Select `view="ram"`
for guest data bytes or `view="execute"` for the bytes fetched with active
instruction layers. At a stopped real-mode CPU, decoded instructions include
their runtime CS and IP. A source address may include an explicit project CS.

A QEMU capture with `metadata.static_promotion="qualified-source-capture"`
can be passed to `debug-promote-code` after the session closes. It must cover
ordinary, unpaged RAM inside the selected process's original verified module.
Promotion checks the loader mapping, producer, active layers, and stored byte
extent before creating a child. A capture that splits or changes a relocation
cannot be normalized. Real-mode linear, physical, task-private and older QEMU
captures remain available as observation artifacts.

### Protected-mode DOS LE instructions

For an unpaged 32-bit LE application using a GDT code selector, bind the original
source and capture the instruction at a guest linear address. After closing
the guest, reopen the same project and analyze the artifact offline.

```python
debug.dos_source_bind(expected_source_sha256=doom_exe_sha256)
pc = int(debug.registers()["linear_pc"], 16)
capture = debug.capture_code(pc, space="linear", view="execute", length=15)
# Later, with the original project and its private source store:
with Project(database) as project:
    decoded = project.debug_analyze_le_code(capture["artifact"])
```

The one-shot command is `fdisbull debug-analyze-le-code PROJECT CAPTURE_ID`.
It decodes the first complete instruction in the capture. The result identifies
the LE application, object and offset, the CS selector and its descriptor, and
the instruction in both runtime and preferred-address coordinates. Each
normalized offset32 operand includes its target object and offset and the
fixup record's position in the original carrier. The original MZ disassembly
and version history stay intact.

This unpaged path requires a live protected-source binding, a 32-bit code
segment and file-backed executable bytes in ordinary RAM. A complete internal
offset32 fixup must point into a target object with a verified runtime
placement. A changed relocation operand, a truncated instruction, or an
unsupported fixup stops analysis. Each capture retains the evidence from its
own run and checkpoint epoch. To take a new capture after a cold restore, use
the fresh binding returned by `load_le_source_state`.

### Paged code and LDT selectors

For a protected 32-bit CS selected through the LDT, or code mapped through
legacy 4 KiB/4 MiB or PAE 4 KiB/2 MiB paging, capture the stopped guest linear address directly with
`capture_code(pc, space="linear", length=15, view="execute")`. The capture
matches the stopped instruction to a unique source window in the original LE.
The requested span may also start elsewhere in that file-backed code object
within the current CS. The capture receipt reports
`metadata.offline_analysis="qualified-paged-le-source-capture"` when the
source, descriptor and physical reads agree.

After reopening the project, `debug_analyze_le_code` returns
`address_translation.selector_table`, the observed LDTR selector, and one
`instruction_segments` entry per backing page touched by the first instruction.
Legacy 4 KiB entries include the addresses and raw values of the PDE and PTE.
Large-page and PAE entries record the hardware page size and each table entry
visited. Large-page walks stop at the directory entry.
For an LDT selector the capture checks its cached table against the parent
descriptor in the GDT. A complete offset32 operand can span two pages with
different physical addresses and separate fragments in the original LE file.

Use `save_machine_state` and `load_machine_state` for a machine checkpoint,
then take a fresh capture in the restored session. Each capture establishes
its own translation. Analysis requires one stopped CPU, A20 enabled and
ordinary RAM below the PC memory hole with no active overlay or task-private
view. Long mode and high physical RAM remain outside this path. For a counted trace that follows remaps and selector
changes, select the separate paged source tracking mode.
[Tracking and checkpoint workflow](QEMU_DOS_PROTECTED_SOURCE.md#tracking-paged-code-and-ldt-selectors)

### Promoted runtime versions

The child is a mapped-byte interpretation, not a reconstructed executable.
It retains the original container in its parent and has no replacement disk
image. Only the captured span is observed; all other mapped bytes are inherited
and explicitly unobserved. Unchanged known loader fixups are normalized into
project space. Partial, overlapping, modified or unsupported fixups are refused
rather than guessed. The raw runtime artifact is preserved unchanged.

The analyzer decodes fresh facts and traverses targets from the captured start
with its actual project CS context. Captured general registers are provenance,
not assumptions about other entries. A bounded analysis can leave pending work;
its budget stop is never called stable. A second promotion of the same capture
reuses the child and can continue analysis. A RAM capture and execution-view
capture produce separate siblings, even when their bytes happen to agree.

Ordinary `project.patch(..., version=version)` creates a further authored child.
It does not replace the capture or its parent. Annotations and authorship are
inherited; derived instruction/xref/CFG facts are rebuilt. Disassembly, xrefs,
CFG and stored-state PNG/SVG exports expose temporal provenance. Query the
original explicitly with `version=1` and launch the debugger from that original
version; a temporal interpretation is not a launchable patched EXE.

A stored trace can be compared offline with the interpretation:

```python
comparison = project.debug_trace_view(trace_artifact, version=version)
```

This compares each available instruction's actual byte stream and CS/address
context. It retains the native observation/completion stage, reports unmatched
or unsupported observations explicitly, and never assigns an entire trace to a
version based on address alone. Bytes matching an inherited region are still
unobserved in the code capture. A matching instruction is not evidence that the
whole temporal version executed.

The foreground JSON methods are `debug-promote-code`, `runtime-version-info`
and `debug-trace-view`; all three also work offline through one-shot CLI
commands, for example:

```bash
fdisbull debug-promote-code private.fdb CAPTURE_ID --max-instructions 64
fdisbull runtime-version-info private.fdb --version 2
fdisbull debug-trace-view private.fdb TRACE_ID --version 2
```

Runtime artifacts can contain program bytes. Keep private databases/states out
of Git. The authored branch test proves changed CFG edges, restart and patch
isolation; the DinoPark lookup test proves a changed operand and observed price,
not a completed purchase or reconstructed game binary.

## Feeding observed code versions into patch analysis

For x86-64 Wine/QEMU, `debug_compare_runtime_code` connects two explicitly
promoted captures to the existing regional analyzer. Supply a completed trace
for each interpretation and an explicit live-state contract:

```python
report = project.debug_compare_runtime_code(
    original_child["version"], modified_child["version"],
    original_trace["artifact"], modified_trace["artifact"], contract={})
```

An empty contract keeps all modeled GPRs and FLAGS live. Each trace must contain
at least the modeled instruction and a following pre-instruction state. Capture
the exit instruction too: both the region and its exit boundary must be fully
observed, match the temporal byte interpretation, and have analyzed instruction
facts. A one-event trace cannot supply its missing terminal register state.

The bridge checks the stored artifact hashes, owning source/run, loaded-address
mapping and observed byte view. It retains the native trace's original source
version and records the temporal version separately. Matching an address alone
does not assign execution to a whole code version. It performs no promotion or
artifact mutation implicitly, and authored edits are not treated as observed
captures. An explicit `correspondence` list uses the **original trace identities**
when entries or exits move between encodings. The existing private-RAM evidence
and timeout options are also accepted.

The result's `regional` field contains the bounded difference witness or
equivalence-under-contract report. Equivalent regions retain an expandable
contraction; use `expand_pe_contraction` with the exact original traces. Whole
function/module equivalence, external effects and timing remain outside this
claim. The PE64 model includes register/immediate dword MOV zero-extension into
the full GPR; byte/word aliases and dword memory loads/arithmetic remain unknown.

The same operation is available offline through JSON and the CLI:

```bash
fdisbull debug-compare-runtime-code private.fdb 2 3 TRACE_A TRACE_B --contract '{}'
```

`tests/test_smc_patch_analysis_wine.py` is the native known-source acceptance:
original `MOV EAX,1`, guest-modified `MOV EAX,2`, and an explicitly layered
`MOV RAX,2` encoding control. Its region ends at the native RET pre-state, so
the proof does not interpret RET or infer caller/ABI effects. The guest's
ordinary first/second calls are checked separately. Register seeds and
debugger-directed probes are recorded; exact difference-witness replay on
Unicorn stays distinct from Wine execution. Original captures and static version
1 remain preserved.

## Returning functions, branch coverage and stack memory

`debug_compare_runtime_functions` composes complete PE64 leaf-function path
families for two stable captured code epochs. Every path in a family is bound
to the same explicitly promoted version. It uses the existing instruction,
guard and ordered byte-memory model, including exact unprefixed near `RET`.
The last modeled instruction must be one completed RET followed by an observed
caller-boundary state inside the capture. Calls, immediate/far returns and
within-call code mutation remain outside this profile.

```python
paths = [{"trace": accepted_trace_id, "memory": accepted_entry_exit_ram},
         {"trace": rejected_trace_id, "memory": rejected_entry_exit_ram}]
result = project.debug_compare_runtime_functions(
    before_version, after_version, before_paths, after_paths,
    contract=call_frame_contract, timeout_ms=5000)
```

The contract declares ordinary private RAM, fixed entry RSP/output pointer and
an exact return word through `entry_memory=[{"address": "0x...", "hex": "..."}]`.
These byte assumptions must be nonoverlapping subsets of declared RAM and
agree with the observed entry. Output and spill snapshots remain symbolic
unless explicitly constrained; the analyzer does not silently assume the
whole sampled RAM state. Declared data cannot overlap the observed code epoch.

RET reads a pointer-width word through the same memory safety/alias model,
adds its target constraint to the path domain, and advances RSP by eight bytes.
The function-level proof requires that this is the original entry return slot
and that the final stack pointer equals entry RSP plus eight. The declared
return word must establish the actual caller boundary. Missing return evidence
or an unpinned return word cannot be turned into function equivalence.

The result's `function` field reports recovered guarded cases, register/FLAGS
expressions, final bytes and ordered memory accesses. It proves the feasible
path union covers the entire admitted input domain and compares **every**
feasible cross-family path intersection. A missing branch produces
`incomplete_path_coverage` with an uncovered input, not a contraction. A finite
complete returning path cover supplies a bounded termination result for this
instruction model. `expand_pe_function_contraction` requires the exact original
trace/memory documents and returns them unchanged.

The known-source acceptance in `tests/test_smc_function_wine.py` uses an authored
53-byte function: unsigned `x <= 10` stores/returns `x + constant`; otherwise it
returns `UINT64_MAX` without writing output. It spills/restores RBX, balances its
local stack and consumes its real caller return word. The guest changes the
constant from one to two between calls. A separately labeled execution layer
encodes the same two with a full-width MOV in the same ten-byte window. Native
observations and symbolic source-specification checks retain the spill slot's
post-return mutation, conditional output store, restoration read and RET read.

Use `debug.stack_memory(offset=-8, length=16)` or live JSON
`debug-stack-memory` for a stopped Wine thread's bounded SP-relative read.
Offsets stay within 4096 bytes of current SP, length is at most 256, and the
result has a runtime address rather than a fabricated project address. This is
an observation window, not an OS stack-allocation identity or a RAM assumption.
The fixture's explicit register/RAM resets are recorded assistance; they do not
claim whole-machine, host-file or control-FLAGS rollback.

The offline JSON/CLI method is `debug-compare-runtime-functions`, with
`baseline_version`, `layer_version`, `baseline_paths`, `layer_paths`, `contract`
and optional `timeout_ms`. Existing snapshots, native trace identities and
earlier versions remain immutable. Whole-function results apply under the
declared stable-epoch/call-frame/RAM contract; other threads, traps, devices,
timing, external effects and module initialization/CLI behavior remain unknown.

## Internal calls and mutation during a function

The opt-in `execution_mode="single_threaded_calls_smc"` admits direct internal
`E8 CALL` and unprefixed near `C3 RET`, with at most 16 nested frames. Each CALL
writes its real return word through the ordinary byte-memory model. Every RET
must prove both the matching LIFO stack slot and the expected return target;
the outer RET must consume the original entry word and restore RSP + 8.
Calls outside the declared code image, indirect calls and immediate/far returns
remain unknown. The stable-leaf default keeps its earlier strict contract.

Code is a separate, exact initial byte image, disjoint from the declared data
RAM. Every fetch, including the terminal caller boundary, must agree with the
image after all preceding stores. The proof checks these obligations under
preceding guards; it does not assume a matching fetch to narrow away inputs.
All final code bytes and ordered code writes remain observable effects. This
profile therefore does not erase code-byte differences merely because they
have not yet changed an output. Symbolic mutation is admitted only when the
resulting complete code image is proved fixed under the preceding guards.

The runtime path schema retains immutable native segments and every observed
code version. Split a trace immediately after each instruction that writes code,
capture the whole code span while stopped, then resume with the new capture.
Each segment must contain at least two events; a sequence unable to supply that
evidence remains unsupported by this binding interface. `after_event` counts
completed instructions from the start of the combined path, with zero for the
initial image. A store of identical bytes still requires a separate version.

```python
paths = [{
    "segments": [{"trace": before_store_trace, "version": initial_version},
                 {"trace": after_store_trace, "version": modified_version}],
    "code_versions": [{"after_event": 0, "version": initial_version},
                      {"after_event": 18, "version": modified_version}],
    "memory": entry_exit_ram,
}]
result = project.debug_compare_runtime_functions(
    initial_version, repeat_initial_version, paths, repeated_paths,
    contract=call_frame_contract,
    execution_mode="single_threaded_calls_smc", timeout_ms=10000)
```

Every segment is bound to its own RAM capture, immutable source, native run,
runtime mapping and complete captured span. Execution overlays are excluded in
this mode. Repeated probes retain separate captures even when their complete
initial images match. The comparator composes events without changing native
source identities, and checks the captured timeline against every modeled code
write. Captures and their promoted interpretations keep `execution_proven=false`.
Contractions hash and re-expand the exact segment-derived trace/RAM/code evidence.

The model admits at most eight paths per family, 256 executed instructions per
path, 512 code bytes and 256 declared data bytes. Complete feasible path coverage
and every feasible path-pair effect comparison are still required. Solver
deadlines, missing versions, stale fetches or unproved call/alias obligations
cannot produce an equivalence result.

`tests/fixtures/self_modifying_call_wine.S` is the known-source target used by
`tests/test_smc_calls_wine.py`. An accepted input calls the same value helper
before and after `prepare -> writer` changes its reachable constant from one to
two. It writes `{x+1, x+2}` and returns `x+2`; unsigned inputs above ten leave the
output untouched and return UINT64_MAX. Spill bytes and overwritten internal
return slots remain visible after return. The native acceptance records guarded
probe resets separately from guest-executed mutation, captures each code state,
and checks complete recovery against an independent source specification after
closing and reopening the project. Concurrent mutation, external calls, traps,
devices, timing, other platforms and whole-module behavior remain unqualified.

## PE entry and imported-call contracts

`debug_compare_runtime_modules` / offline `debug-compare-runtime-modules`
extends the bounded instruction model from the original authored PE entry to
an observed `ExitProcess` event. This is module recovery **under explicit loader
and imported-call contracts**, not a proof of Windows, Wine, DLL initialization
or arbitrary OS side effects. It admits a no-CRT/no-TLS/CLR PE64 target with at
most eight paths per family, 256 authored instructions, 512 code bytes and 256
declared data/stack bytes. The existing function profiles remain unchanged.

At the actual stopped entry, use
`debug.capture_module_entry(data_ranges=[...], name="entry.json")`, or live JSON
`debug-capture-module-entry`. The observation binds the original PE hash, entry
address and mapped bases, verifies the selected initialized data against the
original mapped image, rejects TLS/CLR, and captures every resolved IAT word.
It resolves each supported import through the target's loaded AMD64 export
tables, including bounded name/ordinal forwarders. Every raw memory read and
module generation is retained. Offline binding recomputes those resolutions
from the immutable read ledger. This observes the post-loader state; it does
not trace the loader or library initializers that ran before entry.

`debug.import_call(memory_ranges=[...], code_ranges=[...])`, or live JSON
`debug-import-call`, observes one current main-module RIP-relative `FF15` CALL.
It records the completed native CALL, the actual imported entry context and
instruction bytes, the pushed return word, selected RAM/code snapshots and
resolved import identity. Returning APIs run to an owned authored return
breakpoint, which is removed before the final snapshots. `ExitProcess` instead
requires an actual process-exit debug event and matching exit code. Failed or
partial observations remain stored and cannot qualify module recovery.

The first contracts cover `KERNEL32.SetLastError`, `GetLastError` and
`ExitProcess`. A per-thread last-error value and ordered API effects are explicit.
SetLastError has a void return. Only the low 32 GetLastError return bits are
defined; upper RAX bits remain unknown. Win64 volatile GPRs, FLAGS and declared
API stack scratch become opaque environmental choices, checked against the
observed boundaries rather than presumed preserved. Caller RSP alignment and
32 bytes of shadow store are required. Nonvolatile GPR/RSP preservation and
declared code/data frame conditions are checked; library-private memory, SIMD
and other unobserved OS state remain outside the proof. Coupled corresponding
API choices describe the external contract, not implementation equivalence.

A runtime module path contains `segments=[{"trace": id, "version": id}, ...]`,
`code_versions=[{"after_event": 0, "version": id}, ...]`, entry/terminal-entry
`memory`, its stored `initialization` artifact ID, and
`external_calls=[{"event_index": n, "artifact": import_call_id}, ...]`.
Each single-instruction API CALL trace is retained separately. The binder
composes only authored instructions, with explicit API gaps and an actual
foreign imported-entry observation at the terminal boundary. It does not invent
a project address for DLL code or claim to have traced the skipped DLL body.
Code versions still account for every code-writing instruction. Source/run and
temporal identities remain distinct, and captures keep `execution_proven=false`.

The model proves feasible path coverage, all selected GPR/FLAGS and declared
RAM/code effects, last-error state and process-exit argument. It compares the
ordered external effects as well as ordinary memory accesses. A contraction
re-expands only with the exact original trace, API, initialization and code
evidence. Unknown imports, missing termination, stale epochs, changed import
identity or unaccounted memory effects cannot qualify equivalence.

`tests/fixtures/self_modifying_module_wine.S` initializes nonzero PE defaults,
runs the prior nested-call self-modifying function twice, round-trips last-error
state through real Wine APIs and calls ExitProcess. Its source rule is output
`{4,5}`, accepted return 5, unchanged rejected sentinels, rejected return
UINT64_MAX, last-error 0x1234 and exit 7. The native acceptance in
`tests/test_smc_module_wine.py` uses fresh natural entry states, a repeated run,
and an explicitly labeled exit-immediate control. It preserves original and
modified images and verifies saved-project recovery after all guests close.
