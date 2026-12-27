# QEMU/DOSBox parity batch — slices 14–22 (2026-12-06)

**Publication approved by the owner; do not merge as part of publishing.**
This note is pushed with the branch. No product code, allowlist, pin, or CI
configuration changed in this batch: every commit is a test/documentation
receipt plus the PAE gate change described below.

## What the batch does

Thirteen commits on `codex/qemu-atomic-batch-20261124` closing the declared
QEMU/DOSBox parity matrix before DOSBox-X sunset; the first eleven carry the
evidence and the last two are docs-only (`f0e70b9c` this note, `dc2ab1e9` its
tally correction). The pushed head is the branch tip after this reconciliation
commit and is reported in the MR note:

1. `138505a5` declared audio sets at the current head
2. `e23c6501` mapped-mouse set and witness classification
3. `5a0f0001` all declared DOSBox-X legacy sets
4. `5dd1ab7f` isolate the PAE remap gate to the TCG image allowlist
5. `d1e91e36` tighten the PAE cause wording
6. `980fc521` host matrix at the current head
7. `2ad9e9b5` rebuild capability-equivalent legacy witness runtimes
8. `25ccb9e6` identity-checked pre-checkpoint AGI witness candidate
9. `d0bbd456` 43 declared sets with no prior evidence receipt
10. `7f9c6ee0` Doom and comparison sets with pinned private inputs
11. `cc3827f9` close declared-set coverage at 79 of 79 receipts

The only non-receipt change is (4)/(5): the PAE remap gate is narrowed to the
TCG image allowlist, with the cause wording tightened to match the evidence.

## Evidence at head `cc3827f994`

The receipts below were taken at `cc3827f994`. This note is the later
`docs`-only commit `f0e70b9c`; no test evidence changed between them.

- Declared sets: **79 of 79 have an evidence receipt** - coverage of the declared
  matrix, not a parity-complete claim; a receipt can record a failure (see
  Known failures, including the pre-existing `trace-host` case).
- Native-heavy receipts: core 95, layers 27, histories 31, protected-source 18,
  workspace 25 (needs `FDISBULL_QEMU_PROVENANCE`), block-services 31,
  checkpoint 8, authored-task 7, clock-input 109, renderer-frame 48,
  mapped-mouse 31, audio sets, plus scene/memory/movement/trace/raster/
  screenshot sets.
- Host receipts: consumers 954, runtime-scene-act 1114, clock-input 295,
  checkpoint 218, renderer-frame 151, histories 143, and the rest.
- Doom: the matrix declares **13 `doom-*` sets**; **12 pass and 1 fails**
  (`doom-paired-exit-audio-native`, below) with the pinned private payload (all
  four hashes verified locally). `protected-doom-code-paired` is a separate
  declared set and passes with `FDISBULL_REQUIRE_DOOM_LE_PAIRED=1`. The
  evidence file's 14 entries are those 13 Doom sets plus protected-doom.
- Comparison: `core-paired` 16, `real-mode-code-paired` 2,
  `fallback-dosbox-qemu` 4 passed + 5 opt-in skips.

### Legacy witness runtimes (rebuilt, not historical)

Rebuilt from the pinned `qemu-10.0.13` archive (`4a59b74d…6fa`) with every
patch verified by `patch_sha256`, every file by `base_sha256` before apply and
`patched_sha256` after:

| Build | Patches | sha256 (16) | Purpose |
|---|---|---|---|
| b4 | 4 | `03936ede3c4cb2fe` | retrace witness |
| b5 | 5 | `a908b1a6520e33a6` | press witness |
| b6 | 6 | `6f88caa02cbb2d9f` | type witness |
| w6 | 7 | `948619bba5782219` | mouse-click witness |
| b8 | 8 | `9072a73e9bfa3672` | display-probe witness |
| b9 | 9 | `45ab770ac914a8ca` | vga-configuration witness |
| w9 | 10 | `1bbfc1bc3dbb4942` | mapped-mouse witness |
| agi-legacy | overlay only | `ae9da691eca88e62` | pre-checkpoint AGI witness |

**Identity caveat:** these are capability-equivalent rebuilds with their own
sha256, not the historical witness images. No test asserts a witness image
hash; selection is by capability surface. Treating them as witness substitutes
is a reviewer admission decision.

### Known failures (recorded as-is, not patched)

1. `doom-paired-exit-audio-native` — deterministic, 3/3 runs, **DOSBox-X
   side**. Phase `post-shot-source-site-wait` is raised inside
   `_wait_to_tic_traced(call, view: _DOSBoxView, ...)` in `_run_dosbox`:
   "one-shot source-site breakpoint exceeded the 2s wait"; guest observed in
   the Doom loop at `0x0170:0x1D73xx` / `0x1D7A2E`; no mapped stop surfaced in
   the window, which does not prove the site failed to execute. Cause
   unestablished (native arming/step semantics are not in this repo).
   The QEMU witness runs first in the same test and passes (endpoint 64/84/114,
   ammo 50→49, audio frames > 0, normal exit), so this is not a QEMU native
   blocker.
2. `trace-host` — pre-existing, runtime-specific: 208 passed, 1 failed
   (`test_native_lost_step_reply_is_not_replayed_and_invalidates_live_process`;
   the candidate's GDB-style step injection is not observed). Unchanged.
3. `real-game-paired` — 7 passed, 1 failed, **DOSBox-side only**: at
   `dosbox-round/win` BDA `0x449` reads mode 0 / 40 columns while the FreeDOS
   QEMU image reads mode 3 / 80 and satisfies the oracle. ATTT prints via
   INT21h and never sets a video mode, so each backend inherits its boot
   default. Retiring-lane artifact, not a native-capability defect.

### Optional skips

`runtime-scene1-frame-wait-native` (optional media), `windows-pe32` (needs a
PE sample), `fallback-dosbox-qemu` 5 opt-in rehearsals.

## Transient volume incident

During the Doom batch the worktree volume intermittently refused I/O
(`Operation not permitted` on reads/listings, recovered ~5 s later). Three
Doom checks failed inside that window and passed on immediate re-run; they are
recorded as stall artifacts, not defects.

## What admission requires

- Owner approval to push; reviewer admission of the rebuilt witness identities
  as substitutes.
- No pin change is proposed in this batch.
