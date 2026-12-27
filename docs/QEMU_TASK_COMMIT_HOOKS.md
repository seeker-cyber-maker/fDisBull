# Task hooks during a DOS private-view switch

With [task-private page views](DOS_QEMU_MIGRATION.md#experimental-task-private-page-views)
enabled, a guest can finish writing its even `FDBTASK1` anchor before the
monitor executes the instruction that commits the next native view. A
breakpoint can fall on that instruction. The outgoing view and the incoming
announcement may share a page, instruction address, CR3 and TSS.

## Reading a stop

`debug-dos-task-observe` and task-scoped hook results expose the following
fields when private views are enabled.

| Field | Meaning |
| --- | --- |
| `announced_task_id` | Lifetime named by the guest anchor |
| `scheduler_generation` | Even sequence in that announcement |
| `native_selected_task_id` | Live registered lifetime selected by QEMU |
| `native_sequence` | Sequence committed by QEMU |
| `selection_committed` | Both identities and both sequences agree at the stopped observation |

When these disagree, the observation has `task_id=null`,
`task_identity=null` and `matches_binding=false`. A task-scoped hook reports
`task-switch`, preserves the native stop and leaves its actions, hit count
and one-shot lifetime untouched. The debugger does not select a view or
complete the monitor's work for it. Inspect the two observations before
choosing to continue. At an expected commit instruction, a subsequent run
can step over the trap and let the guest issue the commit. Recheck the
selection after the next stop. A malformed, faulted or regressing native
receipt remains an error.

For a committed selection, `matches_binding` compares the observed task
with the session's bound lifetime at the stop, after scheduler adoption
and before any temporary hook binding. A hook explicitly registered for B
may run while the session remains bound to A. Its hit then names B and
reports `matches_binding=false`, independent of registration order.
The persisted `hook-hit` and `hook-failed` events include the triggering
breakpoint ID and the same pre-action task evidence for task-scoped hooks.

## Scope and checks

The change applies to execution hooks and watchpoints in linear and source
space on the cooperating monitor path. Existing architectural observations
without private views keep their previous contract.

`tests/test_qemu_task_commit_hook.py` exercises the public observation route,
unregistered and recreated lifetimes, shared breakpoints, sequence-only
and identity-only disagreements, and malformed native replies.

`tests/test_qemu_task_commit_hook_native.py` uses the authored DOS alias
fixture and the existing native layers and checkpoint inputs. It saves at
a V86 hook, restores into a fresh QEMU process and checks the protected-mode
commit instruction on both A → B and B → A. The test checks guarded
register edits, private memory, the guest's shared audit log, hit counts
and DOS termination. This evidence covers the fixture's cooperating
protocol. Vendor DESQview and QEMM scheduling remain unqualified.

## Task memory and restore

`debug-dos-task-memory` accepts an explicitly named inactive view while the
monitor has a stable selection. A retired view or an uncommitted transition
is refused. The debugger compares private-view status before and after the
read and checks each chunk's active flag, including across page boundaries.
Source ownership reads require the selected view.

A cold restore checks the saved lifetime against the fresh architectural
anchor and checks the native private selection against that anchor's epoch,
sequence and lifetime. Enabling private views fixes the monitor UUID and
anchor address for that registry. Rebinding to another registered lifetime
within the same monitor still requires a committed selection.

After DOS returns control to the parent, a surviving anchor or private
page no longer authorizes child task operations. Use `debug-dos-process`
for the termination report. The same restriction applies to a resident
return because the monitor's continued ownership has not been established.
The host cases in `tests/test_qemu_task_lifetime.py` cover these checks.
