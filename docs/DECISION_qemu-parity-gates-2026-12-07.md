# QEMU parity gate decisions - 2026-12-07

Local decision record. Prepared after the owner's decisions were relayed by the
coordinator. **Not published; requires explicit publication approval before any
push.** No code, allowlist, pin, or CI change is part of this record.

## Owner decisions

1. **Legacy witness admission: ADMIT.** The rebuilt capability-equivalent
   binaries stand in for the seven retired witness selectors. Caveat recorded:
   they carry their own sha256 and are not the historical images; no test
   asserts a witness image hash, so selection is by capability surface and this
   admission is a reviewer decision, not a byte-identity claim.
2. **Doom paired sets: NATIVE-ONLY.** Keep the QEMU native halves of the paired
   Doom sets. Retire the DOSBox-X paired cases; they are not required for the
   sunset gate and are not a native blocker.
3. **DOSBox-X declared matrix: KEEP.** Do not remove DOSBox-X from the declared
   matrix in this batch. Parallel runs continue; the matrix is unchanged.

## `doom-paired-exit-audio-native` - corrected classification

- **Proven.** The failure is raised in `_wait_to_tic_traced(call, view:
  _DOSBoxView, ...)` inside `_run_dosbox`
  (`tests/test_doom_dosbox_quit_capture_native.py:230`), after the paired
  test's QEMU witness has passed its receipt assertions in the same run. The
  2 s poll window surfaced **no mapped stop**; the guest advanced ~23-24k tics
  and stood at `cs 0x0170`, `ip 0x1D73xx`/`0x1D7A2E`.
- **Not proven.** That the site failed to execute. Also unverified: native
  `CreateBreakpoint` arms and interacts with `execution.step` as assumed.
  `experimental/dosbox-x/census/agent_server.upstream.cpp` only shows the
  protocol layer does not erase the once record before a mapped native hit
  (`3046-3060`); `CreateBreakpoint` is a virtual runtime-forwarded adapter
  (`622`, `668`) whose DOSBox behavior is not in this repo.
- **Status.** Unfixed; cause unestablished; no fix claim. Retired per decision 2
  for the DOSBox-X paired case; the native half remains.
- **Fix path if ever revived.** Instrumented run recording `breakpoints.list`
  and per-stop records at the failure point, then a test/agent-side change,
  then a rerun of this set and `doom-dosbox-quit-capture-native`. Outside the
  current hold.

## Standing limits

- 79 of 79 declared sets have an evidence receipt; that is coverage, not proof
  the matrix is finished or parity-complete. `trace-host` remains a known
  pre-existing failure, and `real-game-paired` keeps its DOSBox boot-default
  mismatch. The defensible statement is: **no native Doom blocker for the
  sunset gate**, not "no native blocker is open".
- No guest run was performed for this record.
- Nothing here changes the published head or MR metadata; publication of this
  record needs explicit approval.
