# Finite native counted-step gate

## Linux arm64 verification on 2026-12-28

The separately authorized campaign at `d789393a18b3e31cdb8f82bffdba00a65e5d2f00` passed all five cases in
3.720 seconds. The Python, JSON and persisted-script routes observed
7C32h, 7C33h and 7C2Eh. A user breakpoint ended its sequence on the
second dispatch and a write watchpoint on the first. The watchpoint
does not establish instruction completion.

Preparation and the offline check matched all 8,198 source entries and
the same controller revision as the December 27 result. An independent
reviewer admitted the exact pending digest below. The results audit
verified all 33 records, including ten native logs, 583 loaded Python
names from 577 files and 66 executable mappings. The five owners and
the worker exited cleanly. The stopped container and its disk were
removed. This one-use decision is spent.

| Input or result | SHA-256 |
| --- | --- |
| Pending configuration | 441e03cc3fc8f8338c3eaf659186ee71f332db756b1e4725c9d26bfa2c3e3643 |
| Controller result | bf33ff32bae59dc63043b1721749899871beeb35ae182dc8fc997e2b43582259 |
| JUnit | 754b427b065527f7a0181d686cc0461f842cd1b5646d9c07af8e2b63617dd029 |

The scope remains one raw floppy, one 486 CPU, 32 MiB and the standard
clock on the reviewed Linux producer. Earlier results remain separate.

## Linux arm64 verification on 2026-12-27

The separately authorized run on `e7087c0e7de3bc98238b1c9faecd22304b6dffb9`
passed all five cases in 24.897 seconds with no skips or errors. The
ownership and dependency audit also passed. It used a raw floppy, one
486 CPU, 32 MiB, the standard clock and the unchanged first-failure
bounds below. The two prior failures are preserved separately.

| Case | Observed PCs in order | Dispatches | Ordinary steps | Terminal stop |
| --- | --- | ---: | ---: | --- |
| Python | 7C32h, 7C33h, 7C2Eh | 3 | 3 | Step |
| JSON | 7C32h, 7C33h, 7C2Eh | 3 | 3 | Step |
| Saved script | 7C32h, 7C33h, 7C2Eh | 3 | 3 | Step |
| User breakpoint | 7C32h, 7C33h | 2 | 1 | Breakpoint |
| Write watchpoint | 7C32h | 1 | 0 | Watchpoint |

All five QEMU processes exited with code zero. The reviewer verified
33 evidence files, including all ten boot and QEMU logs. The worker
reported 579 module names from 573 files. All 66 observed executable
mappings matched the reviewed list, including the separately verified
FriBidi library loaded by Pillow. The shared core came from the same
project export.

| Identity | Value |
| --- | --- |
| Controller source, local review branch | `ca4449ca31695f76c26e5908da0de8ab1532271d` |
| Reviewed configuration and inputs, SHA-256 | `c238af2fcdadbd0abf384fdbce5a943d6ee50370022a17d15e52fe0ceb9e29f8` |
| QEMU executable, SHA-256 | `5e1b501e61c1110d63713deffabad38db6d6f4857a7f9d29e9f9d0e9eeccecdc` |
| Controller result, SHA-256 | `715679fe875310bdd863569e1ab9b85228df7275ad3a80b7898abe6c130eee56` |
| JUnit, SHA-256 | `5e4d9ca33cbfc582648f2b7534346614ce3a9fdf3df7cbea0cf1e320b70e03f2` |

The run at `2d2a7496` stopped at process ownership preflight before
starting a guest. At `96e06a78`, all five guest cases passed, but the
audit found an unreviewed FriBidi mapping and the worker returned 125.
That attempt lacks a live digest for this mapping and remains failed.
The new controller pins this dependency during preparation and checks the
loaded file independently during the run. Each approval covered one run.

This result applies only to the stated revision and runtime. The endpoints
do not establish instruction retirement, the exact watchpoint access phase,
precise-clock behavior or a change to the DOS backend default.

## Recorded native execution

The historical corrected attempt 02 passed all five authored raw single-vCPU
cases at host source `0ea542e1322cf84ae6e104f9748d0cfeae93a95b`. Its JUnit
timestamp is `2026-11-20T00:47:13.095114+00:00`, or 2026-11-19 in
America/New_York. It reports zero failures, errors or skips. Five fresh QEMU
owners were reaped with return code zero, and ten complete native logs were
retained. The separate exact-source integrated host gate passed 249 unique
cases; overlapping earlier host selections are not additive.

The three Python/JSON/saved-script cases observed PCs `0x7c32`, `0x7c33`,
`0x7c2e`, with final RAM counter `0800` after the authored guest initialized
seven. The first user breakpoint retained one ordinary prefix before terminal
PC `0x7c33`; the first write watchpoint retained no ordinary prefix before
terminal PC `0x7c32`. No later native step dispatch followed either terminal
stop within its counted sequence. These are observed stops;
`instruction_completed` remains null.

| Preserved identity | Value |
| --- | --- |
| QEMU executable SHA-256 | `d4ed54ca5db6088692d29c2e94ceaa3bf654617d5963bb931ff798c6cdc0bb5b` |
| Native producer build revision | `96bc0bc1a813f6784afd5834038163264499854a` |
| Attempt 02 phase result SHA-256 | `ab0644b2193f0afb2012c74b5a3ec25e7623e03b484ff53f510d87ed36f28ac2` |
| Attempt 02 JUnit SHA-256 | `814097f207888d665200657de531df471e2e3ad54ee807e6ff2f59393d617bb2` |
| Private evidence archive | `QEMU-Counted-Step-Evidence-2026-11-20.zip` |
| Archive SHA-256 | `22f14c32940cdb1fb08e41ad00bd6091f429abf89b8a8aabd64dcc6a735de667` |

Attempt 01 remains failed: constructor admission rejected the harness's
unprofiled-default expectation before any VM launched. The corrected controller
admitted the public `qemu-dos` profile's actual CPU 486, 32 MiB and floppy-boot
tuple. Product source, native test bodies, fixture/oracles and bounds were
unchanged. The failed phase result remains
`ada7e7df551e957e732e859f2e649e0df150197604bf64744705028889d48b4c`.

This is historical evidence for the declared raw counted-stop slice, not a
native run on a later host or producer. DOS process/lifecycle, protected source,
DOSBox step-over/reply-schema equivalence, timing and all migration/default/
retirement qualifications remain open.

## Gate contract

The opt-in module `tests/test_qemu_step_count_native.py` contains five cases.
It requires `FDISBULL_REQUIRE_QEMU_STEP_COUNT=1`, first-failure mode (`-x`),
serial execution, and a separately reviewed ownership plugin that installs
`_fdisbull_step_count_owned_gate = "fdisbull-step-count-owned-gate-1"` on the
pytest configuration. Setting the environment variable alone is insufficient.
The historical native result above is distinct from the host peer tests;
the gate declaration alone does not establish another execution.

| Case | Independent observable |
| --- | --- |
| Python `step(count=3)` | INC/NOP/JMP produces three stop PCs and advances the RAM counter from 7 to 8 |
| JSON `debug-step`, count 3 | The same PC/RAM oracle through the public router |
| Saved-script `step`, count 3 | The same oracle, explicit complete/count check and a result-reference assertion |
| Earlier user breakpoint | One ordinary stop followed by the first breakpoint; no third dispatch |
| Earlier write watchpoint | The first watchpoint is terminal; no second dispatch; access stage remains unknown |

Each case creates one fresh authored raw boot image using the existing
`support.qemu_dos_fixture.boot_fixture`. It uses no commercial game, DOS image,
assembler, injected guest opcode, host register write or host memory write.
The native GDB execution wrapper records the actual command/reply without
altering it. Original sequence, JSON/script and partial failure receipts are
retained separately. Source-image hashes and owner reaping are checked.

## Required outer ownership

Run this only under a reviewed controller which pins the exact integrated host
commit, tests, Python/dependencies, selected QEMU/firmware/ELF closure, its own
code/configuration and the ownership helper. Its pending configuration must
remain unadmitted until a separate root review binds those exact bytes.

The controller must reserve a fresh mode-0700 output beneath `/tmp`, outside
Git/symlink ancestry, and set private temporary/cache/config/TargetStore roots.
It must own the actual pytest leader through process-group termination/reaping,
use a subreaper/pidfds for adopted owned descendants, and refuse a pre-existing
selected emulator image. Never select processes for signaling by name.

The owner plugin must hook `QemuMachine.__init__` before startup, record every
actual `on_spawn` Popen, permit exactly one QEMU lifetime per case and five
overall, and verify actual executed-image identity. Install log preservation
before constructor completion: retain `qemu.log` and `boot.log` after reaping
but before the owned temporary directory is removed. Keep primary failures
and secondary cleanup/retention failures distinct.

Proposed bounds are 45 seconds of work plus 10 seconds of cleanup per owner,
275 seconds of aggregate work/owner cleanup, and a 300-second outer worker
budget. Outer preflight and postflight each have 120 seconds; termination,
kill and adopted-child cleanup retain separate 10/5/5-second bounds. Use a
512 MiB monitored output cap, a 256 KiB cap per native log and the retained
40,000,000,000-byte workspace / 512 MiB temporary floors. These are monitored
bounds, not filesystem quotas. Absolute ends cannot be refreshed by a later
step, source observation, postflight check or cleanup attempt.

Success requires exactly five passing cases, zero skips/errors/failures,
exactly five admitted and reaped guest owners, ten complete hash-verified native
logs, all first-stop oracles, unchanged pinned inputs, and no remaining selected
image. The first failure stops the matrix. Preserve it even if later rehash,
cleanup or image observation also fails; do not retry or relabel it.

The initial producer proposal is the separately sealed combined S16+raster
QEMU image with SHA-256
`d4ed54ca5db6088692d29c2e94ceaa3bf654617d5963bb931ff798c6cdc0bb5b`.
Its provenance remains separate from the new integrated Python host revision.

## Scope

These cases establish only the authored raw selected-vCPU composition on the
admitted tuple. They do not establish COM/MZ return or TSR lifecycle,
protected/LE source authority, DOSBox `mode=over`, multi-vCPU/Windows process
stepping, REP/fault retirement, timing or default-promotion qualification.
Host tests separately exercise deadline/input admission, first-stop behavior
and observation/publication failures against deterministic peers.
