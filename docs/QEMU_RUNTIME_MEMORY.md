# QEMU runtime RAM bindings

The native `qemu-dos` session supports `debug-bind-runtime-memory`,
`debug-runtime-memory` and `debug-write-runtime-memory`, plus the corresponding
saved-script operations. Their existing signatures and witness/mask/provenance
fields are retained. The capability is `runtime_memory_bindings`.

A binding identifies an explicitly witnessed RAM region within one owned
machine lifetime. It does not infer an allocation, DOS task, selector, static
source mapping or completed guest frame from its address. `identity.runtime_load`
is `null`; QEMU's initial DOS load evidence remains in `dos_process_info()`.

## Supported address contexts

- Physical bindings use explicit conventional or extended PC RAM. Their address
  identity can survive CPU mode and paging changes between observations.
- Linear bindings require a positively observed, single-vCPU, unpaged real,
  protected or V86 context. They pin the observed mode and A20 state. Extended
  linear RAM requires A20 enabled; real-mode linear bindings stay below 1 MiB.
- Paged linear mappings, ROM/VGA/MMIO ranges, unknown CPU contexts, active code
  or RAM layers, and native task-private views refuse before byte access. Use
  the existing mapping/view-qualified APIs for those other contexts.

Every capture checks the witness again and brackets the data read with stopped
CPU/address observations under the owned VM lock. One inherited host deadline
covers the complete operation; a standalone request has a 10-second budget.
Saved scripts validate each literal parameter before executing any step, even
when other parameters contain result references. Admission does not query the
guest. A lost direct control channel closes its owner and preserves the original
error if cleanup also fails.

## Lifetime and restore

Bindings pin the live VM and native process objects, project/run/version/source,
DOS capture epoch and checkpoint epoch. A replaced owner or advanced epoch
invalidates both binding IDs and names. An explicitly frozen selected CPU/RAM
projection also requires a fresh witness; read-only bindings do not thaw it.

The exact spelling of a generated binding ID (32 lowercase hexadecimal
characters encoding a version 4 UUID) is reserved. A new name cannot turn a
retired ID into an alias for another region. Existing script declarations with
such names remain inspectable. Rename the binding and its references before
running them with QEMU.

Full native restore never reinstalls a runtime RAM handle. After an owned-machine
restore, a caller may create a fresh explicit witness even when the original DOS
source mapping is retired. This grants only a RAM observation, not source or
allocation authority. Closed machines cannot use their former handles.

## Guarded live writes

Writes require equal-sized replacement and expected bytes. The adapter checks
the binding witness, live address context and current bytes, then invokes the
existing QEMU guarded memory writer. It verifies readback and owner/context
continuity, records the edit, and invalidates a binding whose masked witness was
consumed. It uses no save/load operation.

The normal history, selected-state freeze, source-retirement and save-provenance
guards remain active. A dispatched write that fails readback, context validation
or evidence publication closes the owned machine without rollback or replay. A
post-return deadline failure preserves its verified receipt and closes the owner.
Wrong expected bytes detected before dispatch leave guest RAM unchanged.

## Paired program observations

Run the `runtime-memory-paired` and `runtime-memory-routes` selections in
[the work plan](DOS_QEMU_PARITY_WORK.json) on each retained reference
build. Keep each engine's original save format. The comparisons use the
same application bytes and guest inputs and allow different addresses,
run identities and execution timing.

- Five Dice uses a physical entry witness. Read the changing 18-byte
  scorecard by both name and ID through the final score of 37.
- Snake uses an unpaged linear witness. Follow the paused game through
  manual steps, growth, reset and exit. Both programs use keyboard input
  alone. The game data is read-only during these checks.
- The authored STATUS program keeps an identity word and exit byte in
  scratch RAM outside its COM image. A write with a wrong preimage must
  have no effect. The verified edit changes the guest exit from 37 to 42.
  A fresh launch must reject the retired ID and exit 37.
- Through JSON and persisted scripts, deliberately change a receiver's
  byte to 38, then load the earlier checkpoint at 37. The prior names
  and IDs must refuse before a new witness permits an edit. A failed
  script must stop before its valid suffix. A second script supplies the
  observed preimage by reference. The direct and restored paths must
  both reach a normal guest exit of 42.

A historical record remains readable after its owner closes. It confers
no permission to write in another run. QEMU reserves UUID-shaped names,
keeps the source-load record separate and rejects layered and task-private
contexts. Those differences are intentional. The paired contract covers
explicitly witnessed ordinary RAM only.

## Reviewed scope on December 27, 2026

An independent review of staged build `2f23619e` supports the three public
operations for the ordinary RAM contract above. Stable and layers DOSBox-X
executables were distinct. The original programs produced the same eight
scorecards and six growth and reset observations on each pair. After
restoring the authored scratch program, each engine rejected six stale
writes before fresh rebinding. Host tests cover uncertain write cleanup.
No deliberate native transport failure was needed for that check.

The [packaged inventory](../src/fdisbull/data/dos-migration.json) records
the source commit and tree, host, reviewed module set, test and helper
hashes, package identities, runtime and input hashes, selected nodes,
receipt digests and declared differences. The controller pinned the tools
and firmware. Independent review checked the archives, loaded sources,
selections and outcomes. A change of inputs requires fresh review. The
passive report checks code identity without probing the local emulator.

The three reviewed operations leave the protected-mode, task, layer and
device campaigns open. The separate Windows review and the backend
selection policy are unchanged.

## A stopped counter across two guest stops

The [authored counter test](../tests/test_qemu_guest_counter_native.py)
exercises three public JSON methods on one original COM program. At entry,
`debug-memory-snapshot` captures the byte 7 in the current run and epoch.
A guarded `debug-memory-apply` changes it to 40. Replaying that plan,
applying a second plan based on 7, and using the old RAM witness all fail.
The guest increments the byte and independently copies 41 to the next
location before its second stop.

One `debug-memory-rule-tick` changes the counter to 42. A second tick
leaves the recorded progress unchanged. The copied byte stays 41 and DOS
returns 42. Reopening the project verifies both the original snapshot and
the single recorded application. This evidence covers an explicitly
stopped physical byte in a local DOS process. It leaves protected-mode
lifetimes, vendor task identity and the wider source group open.

## Verification scope

`tests/test_qemu_runtime_memory.py` covers public routing, real FDB evidence,
protected LE observations, actual owned-loader replacement, stale handles,
mask/witness consumption, task/layer refusals and uncertain-write cleanup through
the native I/O boundary seam. `tests/test_qemu_runtime_memory_native.py` supplies
authored flat protected LE and paged V86 witnesses with explicit native inputs.
Only executed native receipts establish those runtime outcomes; host tests alone
do not qualify the migration campaign or change the default backend.

The two authored native witnesses passed against the private Linux QEMU ELF
`71bef609647922544bfca23811caa0c08843a09d6b48c70293ab5ebd6cdb1a40`.
They exercised real protected-mode RAM writes and witness consumption, native
owned-checkpoint replacement and stale-handle rejection, and paged V86 linear
refusal with physical RAM still usable. All owners were reaped. These are scoped
RAM contract witnesses; they do not establish allocation ownership, paged linear
binding support or qualification of the entire migration campaign.
