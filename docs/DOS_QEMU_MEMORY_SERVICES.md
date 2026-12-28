# FreeDOS memory services on native QEMU

The [native tests](../tests/test_qemu_dos_memory_services_native.py) run
[authored DOS clients](../tests/support/dos_memory_services.py) against real
HimemX and JemmEx drivers supplied by the caller. Preparation copies the
original boot floppy to a private location and writes the selected driver,
configuration and startup files there. Keep disk images, drivers, projects,
machine snapshots and test temporary directories outside the repository.

## Reproduce

Use a private FreeDOS Floppy Edition image with `\FREEDOS\BIN\COMMAND.COM`,
the native QEMU DOS backend with checkpoint support, matching firmware,
qemu-img, mcopy and NASM. Set the following variables to local paths.

| Input | Variable |
| --- | --- |
| QEMU executable | `FDISBULL_QEMU_DOS` |
| Firmware directory | `FDISBULL_QEMU_DOS_FIRMWARE` |
| Boot floppy | `FDISBULL_QEMU_DOS_BOOT_IMAGE` |
| mcopy, qemu-img and NASM | `FDISBULL_QEMU_DOS_MCOPY`, `FDISBULL_QEMU_IMG`, `NASM` |
| FreeDOS HIMEMX package member `BIN/HimemX.exe` | `FDISBULL_HIMEMX_EXE` |
| FreeDOS JEMM package member `BIN/JEMMEX.EXE` | `FDISBULL_JEMMEX_EXE` |

The first command assembles the clients and checks their layouts without
launching QEMU. Run the second command under the local VM guard where
applicable, with a private output directory selected for pytest and JUnit.

```sh
python -m pytest -q tests/test_qemu_dos_memory_services_fixture.py
export FDISBULL_REQUIRE_QEMU_DOS=1 FDISBULL_REQUIRE_QEMU_MEMORY_SERVICES=1
python -m pytest -q -rs -o junit_family=legacy --junitxml="$PRIVATE_DIR/memory.xml" \
  tests/test_qemu_dos_memory_services_native.py
```

## What the probes establish

* **XMS.** The COM client finds the XMS entry point via INT 2Fh, allocates
  4 KiB, moves a 1 KiB pattern to offset 896, locks the block and erases
  the source. The host checks the returned physical address, pattern,
  zeroed source and untouched destination. An owned machine checkpoint
  captures this state. Both the original machine and the restored machine
  must unlock the handle, move the data back, free the block and return
  DOS exit code 42. With the driver omitted the same client exits with
  code 80 at discovery.
* **EMS.** The raw boot project runs JemmEx with `NORAM` and executes
  the COM client from FDAUTO.BAT. The client allocates two 16 KiB EMS
  pages via INT 67h, fills them with distinct word sequences through
  window zero and checks two separate cold restores. The first saves
  with page 1 visible. The second saves after the guest maps page 0 and
  verifies all 8,192 words. Both continuations map page 1 again, verify
  it and release the handle. The host independently reads the complete virtual window
  at each mapping and checks V86 paging. Repeating these actions after
  cold restore tests the hidden page as well as the visible window. The
  last observation is the successful release, before DOS termination.
* **Cold restore.** The XMS and EMS cases close the original VM and project, reopen
  the database, launch a fresh machine and load the saved artifact.
  The tests check process retirement for the original owner, the fresh
  launch replaced by restore and the final receiver. The XMS case also
  checks that restoration leaves source binding unqualified.
* **HMA and A20.** With DOS low, the guest requests the high memory
  area, queries A20, enables it locally and finds two different words
  exactly one MiB apart. Only then does it change the high word.
  The host checks both addresses, and the guest restores the old word
  before releasing the local A20 request and HMA. The test checks
  driver return values, the final A20 query and restored physical data.

## Microsoft DOS 6.22 on the original 1.44 MB installation floppy

The separate `msdos622-native` selection uses a caller-supplied Disk 1 and
matching expanded drivers. Use only licensed media you already have. Keep
all images, drivers, states and project databases outside Git. The
[fixture](../tests/test_qemu_msdos622_native.py) checks the full input hashes
before creating a private copy. It never runs installation or writes the
original disks.

Set `FDISBULL_MSDOS622_BOOT_IMAGE` to the unmodified Disk 1 image,
`FDISBULL_MSDOS622_HIMEM_SYS` to HIMEM.SYS and
`FDISBULL_MSDOS622_EMM386_EXE` to EMM386.EXE. On the selected release
HIMEM.SY_ comes from Disk 2 and EMM386.EX_ from Disk 1. Both are compressed.
Use the original EXPAND.EXE on a disposable disk, then export the expanded
files. Point the test at the untouched Disk 1.
The usual QEMU executable, firmware, qemu-img, mcopy and NASM inputs are
required. Use a private external target store and a new pytest temporary
directory.

```sh
FDISBULL_REQUIRE_MSDOS622=1 python -m pytest -q --maxfail=1 \
  --basetemp="$PRIVATE_DIR/msdos622" tests/test_qemu_msdos622_native.py
```

* The HIMEM-only floppy uses the Microsoft shell and AUTOEXEC.BAT for DOS
  EXEC. The client locks a block and clears the original transfer buffer.
  Compare all 1,024 bytes in the locked block before continuing. Reopen
  the project, load the checkpoint into a replacement VM and verify the
  same block. Both continuations must copy it back, release it and exit 42.
* The second configuration adds EMM386 in RAM mode after HIMEM. The
  authored EMS client reports its own PSP, handle and page frame. The test
  checks V86 and paging, two different 16 KiB patterns and the physical
  backing of each 4 KiB part. It follows logical pages 1, 0, 1 and release,
  with independent checkpoints at the first and second stops. After release
  the former window is no longer read. This is a raw machine observation.
  It does not establish DOS process source ownership or the return code.

These tests do not change the existing FreeDOS, QEMM or JemmEx profiles.
Other driver versions and configurations require separate evidence.

## Two EMS checkpoint positions, 2026-12-28

Both checkpoints recovered the entire selected 16 KiB page on the local
QEMU build. The original and restored continuations agreed on the guest
report, handle, frame segment, both page digests and release at stage 4.
Each case records the prepared disk, client and driver hashes. The fixture
checks the staged driver bytes against the bytes it read, then checks the
original file again at teardown. The prepared disks can have different
directory timestamps.

## Local observations, 2026-12-11

On macOS arm64 the four native cases passed together in 8.79 seconds.
The three assembler checks passed separately. The XMS block started at
`0x127c00`, and the EMS frame segment was `0xd800`. These are observations,
not fixed addresses required of other environments.

The initial EMS setup used a 16-bit flat project address space too small
for the floppy. A 32-bit raw project accommodates the image while the
guest COM still runs as 16-bit code. An initial HMA check incorrectly
assumed that releasing a local enable always closes the gate. The
packaged HimemX source documents `AX=0, BL=94h` when A20 stays enabled.
This run observed that exact result with A20 enabled before, during and
after. The XMS case does not demonstrate off-to-on switching. The tests do not qualify
QEMM, DESQview, arbitrary drivers, games, or timing parity.

| Input | SHA-256 |
| --- | --- |
| QEMU | `54434b72d53908d81bd6d1c115e62f175ef14216b664ee7809bd96ddf73f30df` |
| Boot floppy | `552f7cbb0625960c050a3e682a4d2121cc2ffdfa9dc9d592ccd49edf179333dc` |
| FreeDOS 1.4 LiteUSB image | `f539d456b792594bc3ca59d4e0f4c23d4f1fee73370c1390b2da245400718d36` |
| HimemX | `abd7a5f5cae2a3a34e577e20097076062dd9177bb754058b35d754537d32fbbd` |
| JemmEx | `4b3046802518739652e0d90b92bbe240ac58870c572e3db9f6bbb94cc7d10ec2` |

## Fast A20 gate and cold restore on an authored PC floppy

The [chipset tests](../tests/test_qemu_a20_native.py) use a separate
512-byte guest on a disposable floppy. The guest runs in real mode with
interrupts disabled and direct I/O access. It owns both scratch locations,
never calls DOS or HimemX, and never changes the host gate. This is
privileged guest machine behavior. It does not establish that an
unprivileged program can change A20 or that XMS will release another
client's lock.

The boot sector reads port `0x92`, clears the reset bit on every write,
and changes the fast A20 bit. At eight stops the guest records the port
readback and two CPU loads. The host checks QEMU's monitor A20 flag and
reads both **physical** words independently. Neither the latch nor a
software query alone establishes aliasing. The low load uses
`0000:8000`. The high load uses `FFFF:8010`, which addresses the same
low word when A20 is off. All word values in the table are hexadecimal.

| Stop | Action | A20 | Physical 0x8000 | Physical 0x108000 | Guest high load |
| --- | --- | --- | --- | --- | --- |
| 0 | Seed distinct words | on | 1357 | 2468 | 2468 |
| 1 | Close gate and save in the off case | off | 1357 | 2468 | 1357 |
| 2 | Repeat reads before any gate write | off | 1357 | 2468 | 1357 |
| 3 | Store through the high address | off | b10c | 2468 | b10c |
| 4 | Open gate and save in the on case | on | b10c | 2468 | 2468 |
| 5 | Repeat reads before any gate write | on | b10c | 2468 | 2468 |
| 6 | Store through the high address | on | b10c | 4d2e | 4d2e |
| 7 | Close gate again | off | b10c | 4d2e | b10c |

Each case completes the original run, closes the process and project,
reopens the database, then loads the raw machine checkpoint into a
replacement QEMU process. The test checks process retirement, checkpoint
identity and every observation from the saved stop onward. The first
resumed sample performs fresh loads before changing A20. The
[assembler tests](../tests/test_qemu_a20_fixture.py) check these boundaries
and the reset-safe port writes in the emitted instructions.

Use the same executable, firmware, qemu-img and NASM variables above.
No boot image or external drivers are needed. Run the second command
under the local VM guard where applicable.

```sh
python -m pytest -q tests/test_qemu_a20_fixture.py
FDISBULL_REQUIRE_QEMU_DOS=1 python -m pytest -q -rs -o junit_family=legacy \
  --junitxml="$PRIVATE_DIR/a20.xml" tests/test_qemu_a20_native.py
```

On 2026-12-11 the QEMU executable listed above passed both direct-port cases
in 3.67 seconds. The A20 sequence was `10001110` in both runs. All seven
observations from the off checkpoint and all four from the on checkpoint
matched, including the saved stop. NASM 3.02 produced floppy SHA-256
`58ecb972c09741dbcd03a6dd53250863c28ce3ba948dc91df70965bd7e8f50f9`.

## BIOS INT 15h A20 services

The native file also includes two firmware cases. Select them with
`-k bios` or use `-k "not bios"` for the direct port control alone.
The BIOS guest contains no port I/O instructions. Its only gate controls
are INT 15h with AX=`2400h` and `2401h`. It requests supported methods
with AX=`2403h` and queries state with AX=`2402h` at every stop, including
the first fresh sample after each cold restore.

Each service call enters with carry set. The test requires carry clear,
AH zero, at least one standard method in BX and a query AL matching
the expected state. The same guest loads, independently observed physical
words and monitor state from the table above must agree. A support mask
does not establish which method the firmware used internally. BIOS
success does not establish XMS lock behavior.

JUnit properties retain the method mask, query sequence and raw status
records. Each record holds three AH/carry pairs (query, last switch,
support), then little-endian BX. The assembler checks and negative
status tests passed locally. The first BIOS launch was deferred while
another managed job held the VM lock. The consolidated native run on
2026-12-11 passed both BIOS cases and both direct-port controls with
the QEMU image listed above. Both BIOS cases reported BX=`0003h` and
AL sequence `10001110`, matching the monitor, guest loads and physical
words at every stop. All eight records per case were `0000000000000300`.
The off and on restores matched seven and four observations respectively.
The BIOS floppy SHA-256 was
`15a7ba0739e13a6cb8801b9831c62456095242b3c771ad5eb613933ffd665ee0`.

## HimemX local locks with an explicit gate method

The original HMA control above uses the default configuration. In the
FreeDOS 1.4 HimemX package, `SOURCE/HIMEMX/SOURCES.ZIP` contains
`HimemX.asm`. Its `seta20method` routine checks explicit options first.
Without one, it selects the always-on routine if A20 is already enabled
at installation. This explains how an already-open gate can remain open
after a local release. The earlier run did not observe which routine was
selected, and status `94h` alone does not prove that another client holds
a lock.

The [explicit-method tests](../tests/test_qemu_a20_xms_native.py) boot
a separate private FreeDOS floppy for each of `/METHOD:BIOS` and
`/METHOD:PORT92` with DOS low. They use the same unmodified HimemX
executable and the same COM client for both options. The assembler test
checks the XMS call sequence and confirms the client contains no port I/O,
INT 15h call or global XMS gate request. The client runs in real mode
and temporarily masks interrupts while comparing memory. This is a
driver-mediated test, not an unprivileged application test.

The guest requests the HMA, obtains a local A20 lock, and finds distinct
low and high words one MiB apart. It writes a marker only to the high
word. At each stop the host checks the XMS query, the guest's two loads,
the QEMU monitor A20 bit and both physical words. Both runs reported
A20 enabled before the first lock. The seven stops were identical.

| Stop | XMS action before query | Gate | Guest high load |
| --- | --- | --- | --- |
| 0 | Local enable and marker placement | on | Marker |
| 1 | Local disable, then checkpoint | off | Low word |
| 2 | Query again without changing locks | off | Low word |
| 3 | Local enable | on | Marker |
| 4 | Nested enable followed by one local disable | on | Marker |
| 5 | Restore the original high word and release the outer lock | off | Low word |
| 6 | Release HMA | off | Low word |

At stop 4 the nested release returned `AX=0, BL=94h`, and the query and
loads showed the outer lock still kept the gate open. Both outer releases
returned `AX=1, BL=0`. The low physical word stayed constant. The high
physical word retained its marker while aliased and held its original
value at the last two stops. Cold restore matched all six reports from
stop 1 onward, including a fresh query before the client reopened A20.
The VM is retired at the final stop with the HMA released and A20 off.
This test does not observe a subsequent DOS exit or identify the driver's
internal instructions from the method option alone.

Use the FreeDOS boot, HimemX, NASM, mcopy, firmware, QEMU and qemu-img
inputs above. Run under the local VM guard where applicable.

```sh
export FDISBULL_REQUIRE_QEMU_DOS=1 FDISBULL_REQUIRE_QEMU_MEMORY_SERVICES=1
python -m pytest -q -rs -o junit_family=legacy --junitxml="$PRIVATE_DIR/xms-a20.xml" \
  tests/test_qemu_a20_xms_native.py
```

On 2026-12-11 both native cases passed in 5.94 seconds with the QEMU,
HimemX and boot hashes listed above. Both JUnit records show
`xms_prior_a20=1`, `xms_gate_sequence=1001100` and
`xms_local_release=000094` (little-endian AX followed by BL).

### Cold restore with two outstanding XMS locks

The original `off` case still saves at stop 1. A second case, `nested`,
adds stop 7 between stops 3 and 4 so that the previous report tags keep
their meanings. At stop 7 the outer and inner local-enable calls have
both returned success. The guest has queried A20 and read the marker,
and the host has checked physical RAM and the monitor A20 bit. This case
saves at stop 7, with A20 on.

On the fresh receiver the first XMS call after restore is the inner
release. The assembler check excludes an intervening enable. The test
requires the saved report and the three new reports to match the original
execution byte for byte. If only the gate bit survived, the driver would
have to reproduce both distinct release results and the corresponding
memory behavior to pass. This observes nesting through the XMS interface,
without inspecting an internal lock counter.

Run the full native file above for both checkpoint positions and both
driver options, or select `-k nested` for the two additional cases.
The JUnit fields `xms_cold_inner_release` and `xms_cold_outer_release`
store little-endian AX followed by BL. `xms_cold_gate_sequence` includes
only the fresh queries after resuming, excluding the saved report.

The four cases ran locally on macOS arm64 on 2026-12-11. Both driver options
reported cold inner release `000094` and outer release `010000`. The queries
after resuming were `01100` for the off-state checkpoint and `100` for the
two-lock checkpoint. Neither case traces the driver's internal method.

## A tracked application with JemmEx

The `jemmex-freedos` guest profile adds a DOS application launch to the
raw EMS boot test. It selects one FreeDOS 1.4 floppy and JemmEx NORAM.
The backend stays `qemu-dos`. Other disks continue to use their own profiles.

Call `fdisbull.jemmex_runtime.build_jemmex_image` with the original image,
driver, a new private output directory and `mcopy=` pointing to the mcopy
executable. The [installed agent example](../src/fdisbull/skills/fdisbull-investigate/references/dos-drivers-and-qemm.md#freedos-with-jemmex)
shows the environment variables. The input image and driver must have the
following SHA-256 digests.

| Input | Digest |
| --- | --- |
| FreeDOS Floppy Edition | `552f7cbb0625960c050a3e682a4d2121cc2ffdfa9dc9d592ccd49edf179333dc` |
| JEMMEX.EXE | `4b3046802518739652e0d90b92bbe240ac58870c572e3db9f6bbb94cc7d10ec2` |

The helper checks kernel and shell bytes, replaces the configuration
and startup batch on its copy, and returns the verified profile. A caller
can also inspect the resulting image with `prepare_jemmex_profile`. Supply
this dictionary to `Project.debugger` as `guest_profile` along with the
profile's `boot_image.path` as `dos_boot_image`. The CLI uses
`--backend qemu-dos --guest-profile jemmex-freedos --dos-startup-batch FDAUTO.BAT`.
On reopen compare the recorded profile digest before accepting new results.
A changed batch changes the profile, even with an identical driver.

The loader requires paged V86 execution and checks the initial program
image. Stopped inspection remains read-only through the V86 RPCs. Use
owned machine checkpoints for recovery. A recovered capture epoch has no
live source binding. Neither a matching driver digest nor a V86 CPU state
alone demonstrates that a particular service call succeeded.

The native suite checks COM, relocated MZ, asynchronous return, a resident
handler, XMS, EMS, high memory, a file cursor and NUL. It also reopens the
[combined ledger](DOS_QEMU_VENDOR_GUESTS.md) and the original ATTT.COM
round from a fresh interpreter. The [queued-key ledger](DOS_QEMU_VENDOR_GUESTS.md#recover-one-queued-key-under-jemmex)
also recovers a key before BIOS consumption, with and without PC speaker
capture. For the paired cases set `FDISBULL_DOSBOX`
to a compatible reference. Use the virtual-clock and precise VGA QEMU build
and the private inputs listed above. No vendor files belong in Git.

```sh
python -m pytest -q tests/test_jemmex_runtime.py
FDISBULL_REQUIRE_QEMU_DOS=1 FDISBULL_REQUIRE_QEMU_MEMORY_SERVICES=1 \
  python -m pytest -q -o junit_family=legacy --junitxml="$PRIVATE_DIR/jemmex.xml" \
  tests/test_qemu_jemmex_native.py
FDISBULL_REQUIRE_QEMU_DOS_OS=1 FDISBULL_REQUIRE_QEMU_MEMORY_SERVICES=1 \
  python -m pytest -q -o junit_family=legacy --junitxml="$PRIVATE_DIR/jemmex-paired.xml" \
  --require-native tests/test_qemu_jemmex_paired.py
```

Compare application data, BIOS input, rendered pixels and return codes for
the ledger. Compare the seven game positions, scores and CP437 screens with
plain FreeDOS and DOSBox-X. Each backend owns its state. The separate
[Microsoft DOS cases](#microsoft-dos-622-on-the-original-144-mb-installation-floppy)
cover HIMEM.SYS and raw EMM386 RAM remaps. They do not extend the tracked
JemmEx application profile. Other manager builds, scheduler behavior, audio
fidelity and exact file-close timing need separate evidence.
