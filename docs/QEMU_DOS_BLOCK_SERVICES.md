# Cooperative DOS block services

A real-mode COM program can ask fDisBull to choose a calculation at a
declared request point. This opt-in profile supports either the game's
original operation or one version-bound common UIL package. A pending
`text.show` request is prepared in Python as printable CP437. DOS retains
ownership of the score and the display. The service never resumes the
guest or opens a media resource.

An ordinary DOS executable has no such interface. The native launcher
keeps custom hostcall opcodes and lab plugins disabled. This is a new
cooperative protocol with a narrow application contract. It does not
establish support for arbitrary executable regions, device effects,
concurrent provider execution, protected mode or general DOSBox parity.

## Try the packaged example

Both the source and the UIL package ship with fDisBull. Assemble
`dos_guest/score_service.asm` using NASM in a private program directory and
create a COM project. The first few bytes hold a short jump, the ASCII
marker `SCOR` and three little-endian 16-bit COM offsets for the request,
the application stop and the score counters. The example emits three
requests in sequence before returning to DOS with exit code 37.

```python
from importlib.resources import files
import json
from pathlib import Path
import struct
import subprocess

from fdisbull.project import Project

data = files("fdisbull")
folder = Path("score-example").resolve()
folder.mkdir()
program = folder / "SCORE.COM"
subprocess.run(["nasm", "-f", "bin", "-o", str(program),
                str(data.joinpath("dos_guest/score_service.asm"))], check=True)
ready, applied, counters = struct.unpack_from("<3H", program.read_bytes(), 6)
db = folder / "score.fdb"
with Project.create(db, program, image="com") as project:
    package = json.loads(data.joinpath("data/dos-score-service.json").read_text())
    revision = project.store_uil_package("score", package)["id"]
```

Launch that project using the [native DOS process profile](DOS_QEMU_MIGRATION.md).
Use one live `qemu-dos` session throughout the following example. This
assumes `debug` is the selected session, with the constants above still in
scope. Only the authored example uses these offsets.

```python
caps = debug.call("agent.capabilities")["native_capabilities"]
if not caps.get("dos_block_services"):
    raise RuntimeError("The selected program does not declare this service")
sid = debug.session_id
base = int(debug.registers()["linear_pc"], 0) - 0x100

def stop_at(offset):
    point = debug.breakpoint(base + offset)["breakpoint_id"]
    stopped = debug.run(timeout_ms=10000)
    assert stopped["outcome"] == "breakpoint"
    assert point in stopped["session"]["stop_reason"]["breakpoint_ids"]
    debug.delete_breakpoint(point)

def service(action, **kwargs):
    return debug.block_service(action, session_id=sid, **kwargs)

choices = [
    dict(region=7, mask=1, priority=3, implementation="original"),
    dict(region=7, mask=2, priority=4, implementation="uil", package=revision),
]
epoch = None
for mask, decision in [(1, "commit"), (3, "commit"), (3, "cancel")]:
    stop_at(ready)
    selected = service("configure", entries=choices, mask=mask, epoch=epoch)
    epoch = selected["epoch"]
    pending = service("begin", epoch=epoch)
    identity = dict(epoch=epoch, ticket=pending["ticket"])
    if decision == "commit" and pending["remaining"]:
        for event_id in reversed(pending["remaining"]):
            service("notify", event_id=event_id, **identity)
        assert service("join", event_ids=pending["remaining"], **identity)["joined"]
    reply = service(decision, **identity)
    assert reply["delivery"] == "readback-verified"
    assert reply["guest_consumed"] is None
    stop_at(applied)
    raw = debug.memory(base + counters, space="physical", length=10)["hex"]
    print(struct.unpack("<5H", bytes.fromhex(raw)))
exit_result = debug.run(timeout_ms=10000)
assert exit_result["process"]["termination"]["code"] == 37
```

The counters in order are original choices, UIL choices, cancellations,
score and displayed bytes. The expected tuples are `(1, 0, 0, 12, 0)`,
`(1, 1, 0, 35, 13)` and `(1, 1, 1, 35, 13)`. The original adds 7 and 5.
The supplied UIL multiplies those inputs. Its two text requests form
`Score updated` even when prepared in reverse order. The application prints
the message once. Cancellation leaves the score and display unchanged.

## Agent interface

Use the `debug-block-service` JSON method with `run`, `action` and the
corresponding parameters below. The Python method is `debug.block_service`.
Read `status` first. Every other action needs the current `session_id` and
`epoch`. Pass JSON `null` for the initial epoch. Each successful selection
changes the epoch. The selection is local to the live machine.

| Action | Additional arguments | Result |
| --- | --- | --- |
| `status` | None | Current ownership, selection epoch, pending ticket if any and last disposition. |
| `configure` | `entries`, `mask` | Select one highest enabled priority per region. Reject ties and changes with a pending ticket. |
| `begin` | None | Observe the guest at its declared stop. Issue one ticket for a new request sequence. |
| `notify` | `ticket`, `event_id` | Prepare that text in Python. A duplicate reports its prior preparation. |
| `join` | `ticket`, `event_ids` | Join the requested set together only when every member is ready. Report any missing IDs. |
| `commit` | `ticket` | Require every request joined. Write exactly one verified original or UIL reply. |
| `cancel` | `ticket` | Reply with the explicit guest cancellation command and no output. |
| `discard` | `ticket` | Abandon host work without writing to the guest. This consumes the sequence for the current lifetime. |

The 16-bit nonzero mask enables entries with at least one common bit. Up
to 32 entries are accepted. The region number is a positive 16-bit integer
and priority is an unsigned 16-bit integer. Every UIL entry, including a
masked entry, must identify an immutable package from the current project
version. The single function takes two unsigned 16-bit words and returns
one. It may propose up to 16 text requests totalling 80 bytes. Prepared
text has no visible effect until the guest reads and acts on a response.

## Guest interface

The COM ends in a 106-byte service record. All words are little-endian.
Only the signature and stop offset are initialized in the executable.
The guest fills the request, clears the reply and stops at the declared
COM offset. The executable and the fixed header must remain unchanged.
The host never accepts a caller-supplied address or reply bytes.

| Offset | Bytes | Field |
| --- | ---: | --- |
| 0 | 8 | ASCII `FDBUIL1` and NUL |
| 8 | 2 | COM request IP including the 0x100 load offset |
| 10 | 2 | Region ID |
| 12 | 4 | Positive, increasing guest sequence |
| 16 | 4 | Left and right input words |
| 20 | 2 | 0 waiting, 1 original, 2 UIL, 3 cancelled |
| 22 | 2 | UIL score, otherwise zero |
| 24 | 2 | Number of text bytes |
| 26 | 80 | Ordered CP437 payload padded with zeroes |

The runtime checks the live process, PSP and allocation, stopped real-mode
CPU, source and version, request bytes, machine revision and active owner.
The typed reply uses the existing guarded RAM binding and readback path.
Active RAM or execution layers and task-private mappings are excluded.
A stale selection, wrong site or missing implementation fails before a
reply. An uncertain write closes the owner without replay or automatic
fallback. Inspect the retained `dos-block-response` record and guest
observations separately.

After a restore, request a fresh selection and a new ticket for an unanswered
guest request. No host ticket, notification or joined state is restored.
A committed reply already in the restored guest record cannot be issued
again while that record is nonzero. The same guest sequence in a different
restore branch is a separate invocation. This protocol has no exactly-once
guarantee for external services.

## Verification

Run `python -m pytest -q tests/test_qemu_dos_block_services.py` for the
bounded host checks. The corresponding native file exercises the packaged
COM under QEMU, including checkpoints before and after a committed reply
and an independent JSON server. The `block-services-native` selection in
[DOS_QEMU_PARITY_WORK.json](DOS_QEMU_PARITY_WORK.json) requires the native
DOS boot, copy and checkpoint inputs plus NASM.

### Requests in separate sessions

Two SCORE.COM guests can each wait for one request on the same JSON server.
The test joins different events in each guest and checks both reply slots.
Swapping a session, ticket or notification must leave both requests unchanged.
One guest applies the score and CP437 text. The other cancels. Their counters
and reopened journals must agree with those decisions.

A separate test saves at two different points. Restarting after a partial
join requires a new ticket and fresh notifications. Restarting after a
committed reply preserves the typed bytes. A second commit must refuse,
and only the guest applies the pending result.

### A program with two regions

The [two-region fixture](../tests/fixtures/dos_block_regions.asm) requests
an original addition in region 11, then a UIL product in region 29. A
disabled region and an expired selection must leave the reply empty.
The guest accumulates 13 and 28, displays the two totals and six CP437
bytes, and exits with 41. Neither controller response changes the guest
counters before execution resumes.

The fixed request trailer has one reply slot. These cases cover separate
sessions and successive requests in one program. Multiple outstanding
requests in a single guest and other effect types remain open.
