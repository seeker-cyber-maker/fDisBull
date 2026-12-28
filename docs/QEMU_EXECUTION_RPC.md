# DOS execution control on QEMU

An active QEMU DOS process session accepts four local `call()` methods.
The caller must own the live session. Every request may include its
`session_id`. Raw boot sessions and remote endpoint protocols have separate
contracts.

| Request | Arguments | Observed result |
| --- | --- | --- |
| `execution.continue` | none | A new operation ID and a running acknowledgement, even if the process has already returned |
| `execution.pause` | none | A second ID for the pending continue. A delayed stop may still be in progress |
| `execution.wait` | `operation_id`, `timeout_ms` from 0 through 600000 | A pending observation with `running: true`, or the retained terminal state and stop reason |
| `execution.step` | `mode` equal to `into` or `over` | A synchronous first stop with its native receipt. No operation ID |

For a program known to spin, a caller can poll and then request a stop.

```python
start = debug.call("execution.continue")
reply = debug.call("execution.wait", {"operation_id": start["operation_id"], "timeout_ms": 0})
if reply.get("running"):
    pause = debug.call("execution.pause")
    reply = debug.call("execution.wait", {"operation_id": pause["operation_id"], "timeout_ms": 3000})
```

A poll asks for one native status even at zero. The interval limits polling
between observations. Each transport operation remains bounded by its own
deadline and any enclosing deadline. A pending reply leaves execution alone.
After a pause, poll either ID until terminal. A parent return that wins the
race supplies the real exit. Unknown native stops retain their native status.
Direct `status()` and `pause()` observations also resolve the pending pair.
Only the latest pair survives, local to that machine and DOS process lifetime.
A new dispatch, restore or closed session invalidates the IDs.

The session always retains its private DOS return control. Direct
`resume()` still requires it to be the only point. With no user points,
the local client also uses QMP and may have no GDB stop packet.

When `agent.capabilities` reports `breakpoints.async_persistent`, a stopped
single-CPU real-mode child can use `execution.continue` with
[persistent local controls](QEMU_DOS_BREAKPOINT_RPC.md). All user points
must be current persistent execution or data controls created through
`breakpoints.create` or the explicit [project view](QEMU_DOS_BREAKPOINT_RPC.md#use-a-project-address). Keep hooks, active layers, automatic
runtime tracking, an armed save stop and queued or scheduled input out of
this run. Use bounded `run()` for one-shot points and direct machine controls.

One continue reserves the GDB connection for one stop. A zero-duration
wait can report `running=true`, `native_running=false` and
`awaiting_stop_reply=true` together. The operation is pending while the
machine is stopped. Poll the same ID. If the packet is still absent five
seconds after the first such observation, a subsequent poll closes the
original owner. A received packet is checked against fresh QMP state
before reading the CPU. The reply preserves `native_stop` separately
from `stop_reason`. A pause at an armed address alone cannot identify
a breakpoint. A data stop must match the watched interval and access class. A range
stop preserves the reported watch base without inferring the access width.

A verified DOS helper report supplies
`guest_exit` or `guest_tsr` with the parent's observed AH=4Dh code and
termination type. DOSBox-X records the request at DOS termination. These
values answer different questions. QEMU omits `requested_exit_code`.
The selected process may have exited while its QEMU machine is stopped.
Revisions are cooperative session revisions. A synchronous step retains the
QEMU observation in `native_result` and projects verified DOS register fields
when available. The [shared client](DOS_QEMU_CONTROL_CLIENT.md) shows how
to inspect the same stop through the local control RPCs.

## Stop the owned DOS machine

For the local QEMU DOS client, `session.stop` requires the current session
ID and explicit `scope='owned-machine'`. A successful call closes the
private machine and persists a `dos-session-stop` event. Call only when you
are finished with that VM. Save any required state first. Pause and resolve
outstanding execution before requesting shutdown.

```python
session_id = debug.session_id
request = dict(session_id=session_id, scope='owned-machine')
op = debug.call('session.stop', request)
receipt = debug.call('execution.wait', dict(
    session_id=session_id, operation_id=op['operation_id'], timeout_ms=0))
```

Only this terminal operation is readable on the closed session. Repeating
the same request returns the same operation. Its result reports the reaped
host process, its return code and the last DOS process state. The host
return code cannot tell you how the DOS program ended.

| At the request | QEMU reason | Evidence |
| --- | --- | --- |
| Active DOS child | `session_closed` | Machine teardown. No observed program exit or exit code. DOSBox-X uses `program_exit` for the paired early stop. |
| Normal parent return | `guest_exit` | The previously observed DOS termination report. |
| Resident child | `guest_tsr` | The previously observed resident return. Closing also ends this machine's resident state. |

If QEMU disappears while the selected program is stopped, the next
`dos_process_info()` observation can discover that loss before a close
request. The [emulator-loss check](../tests/test_qemu_dos_owner_loss_native.py)
verifies the active process becomes `observation_failed`, its live ranges
are withdrawn, and the project still has no DOS return after reopening.
Keep that failure distinct from an explicit `session.stop`.

Failure to reap, an unclean process result or a failed receipt write prevents
a successful reply. Inspect the original project and cleanup evidence before
any further action. The [paired tests](../tests/test_qemu_dos_shutdown_native.py)
verify these stops on identical COM files and reject a pre-restore ID on a
replacement machine. Program-only termination on a running QEMU guest
remains unavailable.
See [step-over limits](QEMU_PAIRED_DOS_STEPS.md).

## Reproducing the comparisons

Use the `paired-dos-execution` profile in
[DOS_QEMU_PARITY_WORK.json](DOS_QEMU_PARITY_WORK.json) with a matching
DOSBox-X binary, QEMU with the required virtual clock and retrace support,
FreeDOS disk, firmware, mcopy and NASM. Run the listed native cases serially
under the host VM admission procedure. Check the test counts and skips.

The paired control case stops before a store, observes the stored byte
change from 00h to 34h and then verifies a normal exit with code 37.
The QEMU-only `dos-async-controls-native` cases repeat those observations
on pipe and Unix socket transports with a second unused point still
armed at exit. A separate pause case checks a spinning child left 55h in RAM.

The loop writes 1234h, increments the word once and spins at 010Ah.
Both engines must retain 1235h after polling and pausing.
QMP can pause while the CPU is servicing a real-mode interrupt, so the QEMU
stop need not have IP 010Ah. The paired test verifies the selected DOS process
is still active and compares the stored word at that stop.
Other authored
programs exit normally or stay resident with code 37. The suite also checks
[large MZ relocation](DOS_QEMU_MZ_PROCESS_PAIR.md) and
[the selected process across EXEC](PAIRED_DOS_COMPLETION.md).
These cases leave register schema, guest-time, unsupported step-over modes,
other transport consumers and general application compatibility open.
