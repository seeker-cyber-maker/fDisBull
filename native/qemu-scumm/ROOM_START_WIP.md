# Durable room START phase

The December 1 acceptance covers the authored START stop for direct and variable LOADROOM. See [Authored START acceptance](#authored-start-acceptance-2026-12-01) for the tested matrix and its limits.

## Initial source checkpoint, 2026-11-25

This is an incomplete source-only work checkpoint on qualified parent `28603073410fd1399576e798eccdbc02e063fe54`. It is not a build or guest candidate and must not be treated as a completed or qualified transition.

The draft combines the existing Amiga stopTalk and fade plans, repeats their live checks, reserves a copy of the continuation identity before applying the owners, advances the record to the exit phase, and retains a nonretiring blocked LOADROOM. An active record gates a second dispatch. These changes have not received integrated behavioral tests or independent review.

Required next: implement and independently validate source-ordered typed PARTIAL SCENE records with a distinct transition epoch/ID, hook partial capture into the nonretiring event3 boundary, expose a checkpoint-bound continuation getter, and exercise the real canonical dispatch across masks, reset, stale/changed source and owner inputs, repeated dispatch, journal loss, and parent loss. Ensure no capture is held across children and no partial phase gains DISASM credit. Review live owner and continuation atomicity and source ordering before any guest. Real exit/name/scheduler, resource-aging and later room setup phases remain dependencies. The current code has not yet established those contracts and must not be run as a native candidate.

A strict C11 syntax-only check passed for `full_runtime.c`, `room_start_phase.c` and `room_stop_talk_callsite.c` before this checkpoint. No build, behavioral test or guest run was performed for the WIP.

## Continuation, 2026-12-01

The source now stages source-ordered typed dialog, text UI and Amiga room START changes in an event-3 PARTIAL SCENE record. The record carries the reserved continuation epoch and ID; it gives no DISASM or retirement credit. A stopped QOM getter exposes the continuation and the current checkpoint. The blocked LOADROOM path passes its committed START capture to event-3, and the Meson source list includes the new producer.

The focused host contract and neighboring checks passed (19 tests, 38 subtests). The four affected QEMU translation units passed syntax checks, and an isolated `qemu-system-scumm` build completed. No guest execution, automatic scene composition, child invocation or original-game comparison has been demonstrated for this revision. The current branch is still a candidate, not a qualified transition. Next verify the authored START fixture through the new binary across masks, reset, repeated dispatch, source changes and observer loss before extending later room phases.

## Native START slice, 2026-12-01

The isolated native QEMU binary ran the authored direct `72 02` and variable `f2 28` LOADROOM forms. Both stopped on the nonretiring room transition at the LOADROOM PC with a live `after_start` continuation. The real owner snapshots showed `have_msg=0`, `talk_delay=0`, text next position `(7,18)`, and room effect fields `(0,0,9)`. Seven source-ordered changed-only PARTIAL SCENE records were emitted with a bound transition epoch/ID; the direct form had no retirement record and the variable form had one preceding setup retirement. The portable events-3 composer accepted both real packets. The direct/variable observation used mask 3 and capacity 128.

`room_start_scene_composition.py` now binds a START stop to the parent source, continuation checkpoint, composed room/dialog/audio/actor snapshots and typed journal. `test_room_start_phase_native.py` defines a 24-case direct/variable, four-mask, three-capacity matrix with repeated-pass refusal, reset/replay and tampered-evidence checks. This matrix is written but has not yet completed: the local VM memory guard refused its launch because macOS reported warning memory pressure. Its pending assertions must not be counted as qualified results. The neighboring host suite still passes (19 tests, 38 subtests); Python syntax and `git diff --check` pass.

Scope remains the authored START phase only. EXIT, child execution, resource aging, later room setup, display acknowledgement and original-game parity have not been established. Do not treat this branch as a complete room transition or a release candidate.

## Authored START acceptance, 2026-12-01

The exact isolated binary `86ac89ad00a1c3d0224b67268a4157924e3583e13e5289ffb847d091b3b7eb89` completed the native START matrix: direct and variable LOADROOM forms, masks 0–3, and journal capacities 0, 3 and 128 (24 cases). Four cases retained all seven typed START records, eight deliberately dropped START records, and the rest did not select SCENE. The continuation and independently composed owner snapshots remained usable even when observation history was absent or lossy. Both forms refused a second pass while blocked. Software and system resets cleared the continuation, and replay created a higher continuation ID. Altered ID, checkpoint, owner and event evidence were rejected.

The variable-mode run exposed an event producer defect: the PARTIAL record's `next_pc` was left at zero. It now reports the blocked parent PC; the continuation separately retains the decoded fallthrough PC. The rebuilt binary and matrix confirmed this distinction.

Six additional native variants passed across both operand modes: missing room authority, missing dialog authority, and an already-clear `do_effect`. The missing-authority cases produced no START continuation or event and left available owners, actor table and resources unchanged. The no-op effect produced six changed-only START records. Host checks passed (31 tests, 38 subtests), as did Python compilation and `git diff --check`.

This qualifies a bounded authored START stop. It does not qualify live original-game intake, old-room EXIT child execution, any later transition phase or a completed LOADROOM. The next native phase needs an admitted source-bound old-room exit script and real scheduler child execution before teardown; the host `room_transition.py` ledger is reference order only and does not provide a native preflight or execution receipt.
