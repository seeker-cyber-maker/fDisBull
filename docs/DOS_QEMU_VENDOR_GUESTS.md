# QEMM and DESQview on native QEMU

These tests exercise two caller-supplied installations. The repository supplies
the clients, assertions and guest control logic. Keep disk images, programs,
checkpoints, screen contents, project databases and their object stores in
private storage. Only use a boot image you are authorized to run.

## Select the inputs

Use the same QEMU build and firmware throughout a restore test. Supply absolute
paths in `FDISBULL_QEMU_DOS`, `FDISBULL_QEMU_IMG` and
`FDISBULL_QEMU_DOS_FIRMWARE`. The QEMU build must support the corresponding
machine and DOS owned-machine checkpoints. Set `FDISBULL_QEMU_DOS_MCOPY`
and `NASM` for the DOS process clients. A source checkout and an installed
candidate must each be tested against their own imports.
For cold QEMM, JemmEx and DESQview continuations, the receiving interpreter
checks the loaded `fdisbull` and `fdisbull_core` paths against its parent
before opening the saved state. The parent checks both paths on return.
A successful comparison records `cold_receiver_imports` in the test XML
without including private paths. This establishes which code ran the
recovery. Each workload still checks its own guest state and next action.

The [work plan](DOS_QEMU_PARITY_WORK.json) names the following private test
sets. Set the `_IMAGE` variable to the disk path and `_IMAGE_SHA256` to its
previously verified lowercase digest. The requirement flags make missing
inputs a failure. No test downloads a driver or writes to the original image.

| Set | Disk variable | Digest for this installation |
| --- | --- | --- |
| `qemm-edr-native` | `FDISBULL_QEMM_IMAGE` | `260f118658e7be83d8a4c58a48afdba408a89e8755a992effdc0aeb08c77febe` |
| `desqview-native` | `FDISBULL_DESQVIEW_IMAGE` | `ab93f28f921ade6e00cb2e80ed2b4981d0f94ad0275131f9a7ac5de0cd8de2cb` |

Run each command in an isolated temporary directory and object store using
the local VM launcher where required. The following commands use repository
paths from the checkout root. Retain the XML in private output storage.

```sh
FDISBULL_REQUIRE_QEMM_NATIVE=1 python -m pytest -q -o junit_family=legacy \
    --junitxml="$TMPDIR/qemm.xml" tests/test_qemu_qemm_native.py
FDISBULL_REQUIRE_DESQVIEW_NATIVE=1 python -m pytest -q -o junit_family=legacy \
    --junitxml="$TMPDIR/desqview.xml" tests/test_qemu_desqview_native.py \
    tests/test_qemu_desqview_pressure_native.py
```

## EDR-DOS with QEMM 9.00

The first installation loads `QEMM386.SYS` through the root `DCONFIG.SYS`
and starts the packaged `FDQPI.COM` from `DAUTO.BAT`. The QEMM driver digest
is `47d53260c3034534c6a6c5fbbde86af38391af1ab2c1874e769e61dd74feff60`.
The boot test matches the stopped helper code and report registers before
reading QPI. It requires an active 9.00 report with 272 captured pages.
After restore, the initial manager observation returns to unknown. The next
read records the new epoch. Equal report bytes establish the restored bytes
and do not by themselves establish a second guest API call.

For DOS EXEC tests a disposable copy of the image gets a minimal `DAUTO.BAT`.
The process launcher appends its helper and stages each authored child in a
private disk copy. The profile `qemm-edr` selects `DCONFIG.SYS` explicitly.
The ordinary `qemm` profile still selects `CONFIG.SYS`. The two choices have
distinct identities, and each selected member is checked at launch.

At EXEC boundaries the CPU must show one V86 context, 16-bit widths, paragraph-based
segment caches, A20 enabled and legacy 32-bit paging. The helper stop, child
entry and return must agree on the selected translation controls. The helper
report, PSP, observed MCB chain and relocated bytes corroborate the initial
load. A TSR may retain an allocation and a vector while the live source range
remains empty. Use `save_machine_state` and `load_machine_state` for continuation.

The EMS client runs under both QEMM and JemmEx. Separate cases save the
process with logical page 1 or page 0 visible. The same 16 KiB window shows
page 1, page 0 and page 1 again. The guest writes different patterns, and
each stopped page walk checks all four 4 KiB physical ranges against the
virtual bytes. Checkpoints must restore the selected mapping before execution
continues. The receiver must acquire new layer identities, even when physical
pages match the producer. The test stops reading the window on handle release.

The XMS client locks a block and verifies its physical payload
before recovering it through the guest API. Both clients continue in the producer
and in a fresh Python interpreter, with matching observed state and DOS exit
code 42. A separate client checks A20 and the high-memory alias across local
XMS enable and release. A further client opens a private scratch file and
the DOS NUL character device. The restored file cursor must start at byte
five. The client reads the exact eleven remaining bytes, including binary
data, checks EOF and exercises the restored NUL handle in both continuations.
These cases leave other managers and arbitrary device I/O open.

The original ATTT.COM round also exercises [stopped reads](QEMU_MEMORY_RPC.md)
during keyboard waits. A clock stop may land in a flat protected 32-bit
context under the selected QEMM paging controls. This allows register and
conventional RAM observations with an explicit address space. It cannot
qualify a helper, entry or return boundary. For the fourth move, a 1 ms
press and gap allow the release to complete before the breakpoint at
ATTT.COM IP 0723h. The test verifies the five input setup bytes and an empty
keyboard queue on both sides of the restore. A fixed elapsed time can leave
the CPU in a BIOS ROM page outside the checkpoint's RAM scope. A fresh
interpreter restores the four-move position, wins, resets and exits through DOS.

The separate `qemm-game-paired` test set also needs the `paired-dos` profile.
It compares seven positions across DOSBox-X, QEMU with FreeDOS and QEMU with
EDR-DOS and QEMM. The observations include the board, players, winner, scores,
move count and text characters. Each engine uses its own checkpoint format.
The test excludes raster appearance and timer phase.

### Combined memory, file and input recovery

Use `qemm-ledger-native` with the same QEMM disk and NASM. Select a patched
QEMU with virtual time, precise VGA, frame key input, instrumented checkpoints
and source stream invalidation. `qemm-ledger-reference` runs only the authored
COM under DOSBox-X. To compare both routes, also supply `FDISBULL_DOSBOX` and run
the `qemm-ledger-paired` selection under the host's VM procedure.

```sh
FDISBULL_REQUIRE_QEMM_NATIVE=1 python -m pytest -q --require-native \
    -o junit_family=legacy --junitxml="$TMPDIR/ledger.xml" \
    tests/test_qemu_qemm_ledger_paired.py
```

The [authored ledger](../tests/support/qemm_ledger.py) keeps eight bytes in
a locked XMS allocation and four bytes in each of two logical EMS pages. It
writes the 16-byte record to a new private DOS file, clears the source buffer
and reads the first five bytes. The checkpoint captures a red VGA screen,
an open cursor, the second EMS page mapped and Shift held.

The receiver opens the project in another interpreter. The owned-machine
restore must replace the live session, retire the inherited raster and leave
the program source unbound. Both continuations start a new video stream
without advancing the guest. A stale stream may no longer address a frame.
The BIOS must report `A` with scan code 1Eh. DOS must read exactly eleven
more bytes and reach EOF on the original handle. The client reconstructs the
same record from XMS and both EMS pages, releases both allocations, and
paints green. Both paths compare all 64,000 RGB pixels, BIOS ticks and the
virtual clock at the declared stops through the start of file close.

Closing the dirty file can take different guest time on each path. Inspect
`ledger_original_close_ns` and `ledger_restored_close_ns` separately. Both
closes must succeed. Only then does a new read-only handle check the saved
record, followed by DOS exit 42. DOSBox-X supplies a separate oracle for the
file cursor, payload, readback, key, red and green pixels, and exit. Its
keyboard releases use separate delivery windows. No cross-engine timer or
allocation identity is assumed. The private launch disk is disposable.

### Recover a pending key under QEMM and JemmEx

The `qemm-ledger-native` and `jemmex-native` selections each exercise
the same DOS program with and without PC speaker capture. The test sends
the A key down while the program is stopped with Shift held and its file
cursor at five. Registers, guest time and the empty BIOS queue must remain unchanged.
A pending byte must be visible in the keyboard device. The test saves that
state before the first guest read and sends no second key down.

A fresh interpreter must recover the same keyboard controller and queue
contents under new ownership. It refuses a release from the old session.
Both continuations go directly to the file-read stop. The BIOS queue must
advance by one word and be empty again. The application checks Shift+A,
the unread file suffix, EOF and the XMS and EMS data, paints green and
checks for any extra keystroke after release. Each path reads back the file
and returns 42. The earlier waiting frame is deliberately omitted here.

The speaker case also validates the saved PCM prefix and the new tone
after the guest handles the key. It does not run a second waiting interval
at the first frequency.

The `qemm-ledger-paired` and `jemmex-paired` comparisons use the same client
bytes on DOSBox-X. When the QEMU key is pending at save time, compare the
last completed red screen from before delivery. Waiting for another frame
would allow input to reach the guest. Both programs must produce the same
green pixels, file bytes, memory record, key and exit status. These cases
cover one saved make on the two pinned profiles. Typematic repetition and
other managers still need separate checks.

### Two notes during the file read

The separate speaker variant under both QEMM and [FreeDOS with
JemmEx](DOS_QEMU_MEMORY_SERVICES.md) programs the PC speaker while the
guest waits for input. The first divisor is 1193. After joining the record,
the guest changes it to 2386 and eventually silences the speaker.

The test decodes the stored mono WAV at 32 kHz. It counts rising edges in
a 125 ms interval away from buffer boundaries and checks each frequency
against the guest divisor. Restoring the machine must issue a new capture
window and retain the original PCM prefix. The uninterrupted and recovered
branches must then capture identical PCM through both notes, with no dropped
frames. The two drivers run independently. Sample counts are local to each
capture and give no guarantee about the host audio device or other mixers.

### Refuse a different memory manager

The `v86-manager-recovery-native` selection requires both manager inputs,
the checkpoint tool and the same QEMU and firmware. It runs
`tests/test_qemu_v86_cold_cli_native.py`. A JSON server saves an owned
machine at the entry of an authored COM. A fresh server must refuse to load
it on the other DOS configuration. The receiving guest must retain its
process and epoch and exit normally. The original profile must reopen the
same checkpoint with a fresh epoch, no live source mapping and the expected
exit code. Both directions are exercised. This checks a machine archive,
which is different from a portable file written by a DOS application.

### Scope of the local V86 review

Both the checkout and the staged wheels ran the eight manager selections.
The source audit binds three supporting selections for host behavior,
protected-mode source handling and authored task switching. Each consumer
uses its original runtime and input identities. Disk copies have separate
hashes because preparing a boot disk can change timestamps.

An earlier source run completed the QPI restores but failed when recording
the saved digest. That failure is retained separately. The corrected case
checks the digest returned by both loads against the original receipt.

At each EMS cut the restored application observed four changed physical
pages on remap and eight fresh layer identities across the two logical
pages. The final stage confirmed release. This verifies observations within
machine epochs. It does not grant authority to reuse an address or handle
after release. The application tests also checked COM and MZ entry, TSR
residency, asynchronous return and a read across a page boundary.

Seven ATTT.COM game and text observations matched the DOSBox-X and plain
FreeDOS runs. The ledger compared the same record, cursor, readback,
keyboard word and VGA colors before and after recovery. The separate
speaker and queued-key cases require the restored samples and saved key
to continue under new owners. File-close duration may vary.

The review excludes EMM386, high memory using PSE-36, other disk layouts,
unobserved manager internals and arbitrary writes. The protected-mode
fixtures are independent of the two V86 application runs. They do not
establish a flat protected-mode stop on either manager.

## DESQview 2.8

The second disk boots a QEMM installation with two menu entries called Native
Target and Native Anchor. Both run the same 734-byte `\DV\MS.COM`. The test
uses guest keyboard input and VGA text predicates. Its execution stops are
debugger observations. It never writes task identifiers or task data.

Menu input separates Alt down and up. The keyboard adapter may accept a
press while an internal tracking stop interrupts the guest. The test keeps
the same Alt lease until a regular execution interval completes or a later
interval after acceptance records a new tracking stop. A stop in the dispatch
window, an interval without dispatch, and a tracking budget with no new stops
do not establish progress. The test uses at most eight 190 ms windows, with
no second press. The release has the same
1,520 ms total budget. Its first window reserves 540 ms for the status
check and input acknowledgement. A lost acknowledgement stops the case.
Only after observing the menu does the helper send the next command.

A foreground window can coexist with a running background copy. At file
offset 90 the test independently checks the current task, process, membership,
source identity and 364 bytes in three source ranges against physical memory.
The return to the first task must keep its identity while some window bytes
change. Menu transitions can briefly leave source placement ambiguous. The
test records those gaps and requires the provider to preserve native lifetime
evidence. Other observation errors fail the run.

A hot restore and a new interpreter each restore the original CPU and all 734
window bytes. They must re-establish fresh task and process identities without
inventing creation events. Reusing the old snapshot or physical certificate
must fail without adding a mapping event. The hot case then closes and reopens
the program at most five times. A repeated numeric handle must have a new
generation in the same capture epoch, with ordered task and process events.
The separate interpreter independently closes the restored task through the
guest UI.

### Task placement with little expanded memory

The pressure test needs the 32 MiB guest layout with BudgetDOS, Native
Target, Native Anchor and Native Occupier. In the private overlay the
BudgetDOS command shell reserves expanded memory with
`C:\QEMM\EMS CREATE DVLOCAL ALL-768K`. Read back the directory in that
window and require 48 of 1,963 pages available. Open Target and record its
active task, process, capture epoch and three source mappings. Put the
window aside, open Anchor and Occupier, close BudgetDOS through the guest
menu and switch back to Target.

Match the stopped task and process again. A title, linear address or shared
copy of the executable cannot select a task on its own. The three ranges
must keep their object offsets, virtual addresses and lengths, with new
physical pages and the same offsets within each page. Check 364 source
bytes against physical memory before and after. Save the relocated task,
load it in a replacement QEMU process and require the same placement and
all 734 window bytes. The new observation must use fresh task and process
identities and reject the prior certificates.

These checks sample individual stops. They do not establish the instant
of relocation, continuous residency, arbitrary scheduler interleavings,
other guest layouts or general application I/O.

### Another program in the DOS window

The `desqview-game-native` selection also needs `FDISBULL_QEMU_DOS_MCOPY`
for the host mtools executable. Run it with the same private DESQview image
and pins as `desqview-native`. The tests use the repository fixture for
[Ancient TicTacToe](../fixtures/freeware-games/tic-tac-toe/original/learner/README.txt).
A source checkout supplies that fixture. A tool-only wheel excludes it.

```sh
FDISBULL_REQUIRE_DESQVIEW_NATIVE=1 python -m pytest -q -o junit_family=legacy \
    --junitxml="$TMPDIR/desqview-game.xml" tests/test_qemu_desqview_game_native.py
```

The test makes a private disk copy, verifies the program bytes and checks
the startup files against the original. It opens the memory monitor and
BudgetDOS, writes and reads a file from the DOS shell, and starts ATTT.COM.
The small window hides much of the board. DESQview Zoom lets the test read
all nine cells and both score fields from VGA text memory.

After four moves the monitor must have the same task and process. The test
saves the machine there. Both a hot restore and a separate interpreter must
establish new monitor identities and reject the old mapping evidence.
Switching back to the game must reveal the same four moves. A winning move
must update the score. A new round must clear the board and keep that score.
After leaving the game, `TYPE` must display the original file. The hot branch
also rewrites the file and verifies that change before the second restore.
Neither run may change the prepared disk or the original installation.

The test checks the two applications separately. The monitor still has
three verified source ranges. For the pinned disk layout, a previous
observation suggests a candidate linear address for the game. A breakpoint
after the game's DOS keyboard read is useful only if the stopped CPU,
the automatic tracker and independent physical reads agree. The game
must have a distinct task handle and a distinct owning process.

At that stop the game has received the key and has yet to apply it. The
test checks AL, the board and the counters. It verifies 1,736 source bytes
in two ranges. The 19 intervening bytes remain mutable game data. A
separate virtual and physical comparison checks those bytes without
classifying them as code. Selecting the occupied first square must leave
all four moves intact. After each restore, the test must observe the
application in the new epoch, reject the old source evidence and see the
same new task receive the winning key. It then checks the score on screen.

These observations cover the two stopped programs on one prepared disk.
The shell owns the test file. There is no evidence that the game owns it.

### An input already received by Five Dice

The `desqview-dice-native` selection uses the same prerequisites and a
separate copy of the 32 MiB disk. It adds the original `DICE.COM` and
runs it in BudgetDOS alongside Native Target.

```sh
FDISBULL_REQUIRE_DESQVIEW_NATIVE=1 python -m pytest -q -o junit_family=legacy \
    --junitxml="$TMPDIR/desqview-dice.xml" tests/test_qemu_desqview_dice_native.py
```

After holding the first die and rolling twice, the guest has 3, 6, 5, 6, 5.
The test submits S once and saves immediately after the DOS keyboard call.
AL must contain the accepted key. The input queue is empty. The first score
is still zero. The current task, its process and the stopped instruction must
agree with independent physical reads of the 504 code bytes. A second read
checks the 18 mutable bytes containing the seed, scores, counters and dice.
The code binding excludes those bytes.

Both a replacement QEMU process and a separate Python interpreter must
resume that instruction, reject the old evidence and reach 25 without
another input. Switching to the monitor and back must preserve the scorecard.
The next two S presses must reach 37 and return to the DOS prompt. The
original disk, the prepared copy and the COM must remain unchanged. These
observations leave continuous residency, arbitrary scheduling and other
disk layouts open.

### Scope of the local DESQview review

The source checkout and the installed test wheels used the same private
32 MiB layout, QEMU build and application inputs. The two MS.COM windows
distinguished a reused handle from a new lifetime. Under expanded-memory
pressure the same task retained its process across three moved physical
ranges. ATTT.COM recovered its board. The DOS shell independently
confirmed that its file had reverted to the earlier contents. The Five
Dice checkpoint retained an already consumed key, and the two
continuations produced the same scores and shell return.

One earlier pressure run lost a key-release acknowledgement. An earlier
ATTT run stopped when the required menu did not appear. Another pressure
run saw 44 tracking stops across eight windows but timed out with Alt held.
All three failures remain recorded. QEMU acceptance alone cannot establish
that the guest consumed an input.

The separate authored interrupt tests, protected source checks
and DOSBox-X absence probe supply supporting evidence only. The installation
review excludes gaps between observations, other disk layouts and arbitrary
task interleavings.
