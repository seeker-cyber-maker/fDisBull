/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDB_SCUMM_TRANSACTION_H
#define FDB_SCUMM_TRANSACTION_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "early.h"

/* Journal staging is observer-only. The owner supplies storage only when a
 * channel is enabled; execution and service state live elsewhere. */
enum ScummTxnPhase { SCUMM_TXN_RETIRED, SCUMM_TXN_REQUEST, SCUMM_TXN_COMPLETION, SCUMM_TXN_PARTIAL, SCUMM_TXN_CLOCK, SCUMM_TXN_INPUT };
enum ScummChangeDomain {
 SCUMM_CHANGE_ACTOR, SCUMM_CHANGE_OBJECT, SCUMM_CHANGE_ROOM,
 SCUMM_CHANGE_RESOURCE, SCUMM_CHANGE_SLOT, SCUMM_CHANGE_VERB,
 SCUMM_CHANGE_CONTROL, SCUMM_CHANGE_TEXT, SCUMM_CHANGE_AUDIO,
 SCUMM_CHANGE_SERVICE, SCUMM_CHANGE_CAMERA, SCUMM_CHANGE_UI,
 SCUMM_CHANGE_DIALOG, SCUMM_CHANGE_TEXT_UI, SCUMM_CHANGE_AUDIO_TALK, SCUMM_CHANGE_V0_BITS, SCUMM_CHANGE_GEOMETRY
};
/* Field numbers are interpreted only in their stated domain. Producers must
 * add a domain-specific field before emitting it; raw opcode blobs are not
 * scene changes. Spans are bound to the source identity in the transaction. */
enum ScummActorChangeField {
 SCUMM_ACTOR_X=1, SCUMM_ACTOR_Y, SCUMM_ACTOR_ROOM, SCUMM_ACTOR_COSTUME,
 SCUMM_ACTOR_DIRECTION, SCUMM_ACTOR_MOVING, SCUMM_ACTOR_VISIBLE,
 SCUMM_ACTOR_NAME_SPAN, SCUMM_ACTOR_PALETTE, SCUMM_ACTOR_BOUND,
 SCUMM_ACTOR_SOUND, SCUMM_ACTOR_TALK_COLOR, SCUMM_ACTOR_DEFAULT_TALK_COLOR,
 SCUMM_ACTOR_TARGET_FACING, SCUMM_ACTOR_NEED_REDRAW, SCUMM_ACTOR_EGO_POSITIONED,
 SCUMM_ACTOR_ANIM_REPEAT, SCUMM_ACTOR_SPEAKING, SCUMM_ACTOR_WALK_DEST_X,
 SCUMM_ACTOR_WALK_DEST_Y, SCUMM_ACTOR_WALK_DEST_BOX, SCUMM_ACTOR_WALK_DEST_DIR,
 SCUMM_ACTOR_WALK_POINT3_X, SCUMM_ACTOR_WALK_CURRENT_BOX, SCUMM_ACTOR_FULL_PALETTE,
 SCUMM_ACTOR_COSTUME_NEEDS_INIT, SCUMM_ACTOR_COSTUME_ANIM_COUNTER,
 SCUMM_ACTOR_COSTUME_SOUND_COUNTER, SCUMM_ACTOR_COSTUME_SOUND_POS,
 SCUMM_ACTOR_COSTUME_STOPPED, SCUMM_ACTOR_COSTUME_ANIM_PROGRESS,
 SCUMM_ACTOR_COSTUME_FRAME_BYTE, SCUMM_ACTOR_COSTUME_ANIM_TYPE,
 SCUMM_ACTOR_COSTUME_CURRENT, SCUMM_ACTOR_COSTUME_START,
 SCUMM_ACTOR_COSTUME_END, SCUMM_ACTOR_COSTUME_FRAME, SCUMM_ACTOR_NEED_BG_RESET,
 SCUMM_ACTOR_SCALE_X, SCUMM_ACTOR_SCALE_Y, SCUMM_ACTOR_WALKBOX,
 SCUMM_ACTOR_V0_COMMAND, SCUMM_ACTOR_V0_NEW_COMMAND, SCUMM_ACTOR_V0_REPEAT_NEW, SCUMM_ACTOR_V0_FLIPPED, SCUMM_ACTOR_ELEVATION
};
enum ScummObjectChangeField {
 SCUMM_OBJECT_OWNER=1, SCUMM_OBJECT_STATE, SCUMM_OBJECT_LOCAL_SLOT,
 SCUMM_OBJECT_GEOMETRY, SCUMM_OBJECT_NAME_SPAN, SCUMM_OBJECT_X, SCUMM_OBJECT_Y,
 SCUMM_OBJECT_WIDTH, SCUMM_OBJECT_HEIGHT, SCUMM_OBJECT_WALK_X, SCUMM_OBJECT_WALK_Y,
 SCUMM_OBJECT_PARENT, SCUMM_OBJECT_PARENT_STATE, SCUMM_OBJECT_DIRECTION,
 SCUMM_OBJECT_OBIM_OFFSET, SCUMM_OBJECT_OBCD_OFFSET, SCUMM_OBJECT_OBCD_SIZE, SCUMM_OBJECT_PREPOSITION
};
enum ScummRoomChangeField { SCUMM_ROOM_ID=1, SCUMM_ROOM_PHASE, SCUMM_ROOM_SETUP, SCUMM_ROOM_PALETTE, SCUMM_ROOM_FULL_REDRAW,
 SCUMM_ROOM_DO_EFFECT, SCUMM_ROOM_SCREEN_EFFECT_FLAG, SCUMM_ROOM_NEW_EFFECT };
enum ScummResourceChangeField { SCUMM_RESOURCE_AVAILABLE=1, SCUMM_RESOURCE_RESIDENT, SCUMM_RESOURCE_LOCKED, SCUMM_RESOURCE_FULL_SCRIPT_RESIDENT, SCUMM_RESOURCE_FULL_RESIDENT, SCUMM_RESOURCE_FULL_LOCKED };
enum ScummSlotChangeField { SCUMM_SLOT_STATUS_FIELD=1, SCUMM_SLOT_PC_FIELD, SCUMM_SLOT_IDENTITY_FIELD, SCUMM_SLOT_GENERATION_FIELD, SCUMM_SLOT_YIELD_FIELD, SCUMM_SLOT_DELAY_FIELD };
enum ScummControlChangeField { SCUMM_CONTROL_LIGHTS=1, SCUMM_CONTROL_REDRAW,
 SCUMM_CONTROL_CURSOR, SCUMM_CONTROL_CAMERA, SCUMM_CONTROL_USER_STATE,
 SCUMM_CONTROL_USER_PUT, SCUMM_CONTROL_CUTSCENE, SCUMM_CONTROL_SAVED_USER,
 SCUMM_CONTROL_SAVED_ROOM, SCUMM_CONTROL_SAVED_CAMERA, SCUMM_CONTROL_SAVED_CURSOR,
 SCUMM_CONTROL_OVERRIDE_PC, SCUMM_CONTROL_OVERRIDE_SCRIPT, SCUMM_CONTROL_SENTENCE_COUNT,
 SCUMM_CONTROL_UI_REVISION, SCUMM_CONTROL_VAR21, SCUMM_CONTROL_VAR26,
 SCUMM_CONTROL_VAR27, SCUMM_CONTROL_VAR28, SCUMM_CONTROL_VAR29, SCUMM_CONTROL_VAR38, SCUMM_CONTROL_YIELD };
enum ScummVerbChangeField { SCUMM_VERB_ID=1, SCUMM_VERB_X, SCUMM_VERB_Y,
 SCUMM_VERB_SAVEID, SCUMM_VERB_IMG, SCUMM_VERB_COLOR, SCUMM_VERB_HICOLOR,
 SCUMM_VERB_DIMCOLOR, SCUMM_VERB_TYPE, SCUMM_VERB_CHARSET, SCUMM_VERB_MODE,
 SCUMM_VERB_KEY, SCUMM_VERB_CENTER, SCUMM_VERB_PREP, SCUMM_VERB_NAME_SPAN };
enum ScummCameraChangeField { SCUMM_CAMERA_CURRENT_X=1, SCUMM_CAMERA_DESTINATION_X,
 SCUMM_CAMERA_SCREEN_START, SCUMM_CAMERA_MODE_FIELD, SCUMM_CAMERA_FOLLOW_ACTOR_FIELD,
 SCUMM_CAMERA_MOVING_TO_ACTOR, SCUMM_CAMERA_GENERATION, SCUMM_CAMERA_MIN_VARIABLE, SCUMM_CAMERA_MAX_VARIABLE, SCUMM_CAMERA_POSITION_VARIABLE };
enum ScummUIChangeField { SCUMM_UI_MOUSE_OVER=1, SCUMM_UI_SCREEN_START, SCUMM_UI_SCREEN_END, SCUMM_UI_GENERATION };
enum ScummTextChangeField { SCUMM_TEXT_ACTOR=1, SCUMM_TEXT_X, SCUMM_TEXT_Y, SCUMM_TEXT_RIGHT, SCUMM_TEXT_CENTER, SCUMM_TEXT_OVERHEAD, SCUMM_TEXT_CHARSET, SCUMM_TEXT_GENERATION, SCUMM_TEXT_SLOT_COLOR };
enum ScummServiceChangeField { SCUMM_SERVICE_REQUEST=1, SCUMM_SERVICE_REPLY, SCUMM_SERVICE_REJECTION };
enum ScummDialogChangeField { SCUMM_DIALOG_HAVE_MSG=1, SCUMM_DIALOG_TALK_DELAY, SCUMM_DIALOG_KEEP_TEXT=5 };
enum ScummTextUIChangeField { SCUMM_TEXT_UI_NEXT_LEFT=1, SCUMM_TEXT_UI_NEXT_TOP };
#define SCUMM_TXN_IMPLICIT_MAX 64
typedef struct ScummTxnWrite {
 uint32_t index;int32_t before,after;
} ScummTxnWrite;
typedef struct ScummTxnIdentity {
 uint64_t operation_id, slot_generation, retired, tick, service_id, service_epoch, clock_epoch;
 uint64_t transition_epoch, transition_id;
 uint32_t clock_delta;
 uint32_t pc, next_pc, body_offset, body_size, object_id, entry_id;
 uint32_t source_id, resource_id;
 uint16_t slot;
 uint32_t size;
 uint8_t source_kind, resource_kind, opcode, phase;
 uint8_t resolved_count, has_destination, branch_taken, has_decoded;
 uint16_t write_count;
 ScummTxnWrite writes[256];
 uint8_t implicit_write_count;
 ScummTxnWrite implicit_writes[SCUMM_TXN_IMPLICIT_MAX];
 ScummInsn decoded;
 uint32_t destination,service_upper,service_reply;
 int32_t service_max_signed;
 uint8_t service_kind;
 int32_t resolved[SCUMM_ARG_MAX], destination_before, destination_after;
 char resource_sha256[65], code_sha256[65];
 uint8_t bytes[SCUMM_INSN_MAX];
} ScummTxnIdentity;
/* field and subject are defined by the domain-specific producer. String or
 * byte changes use immutable resource spans rather than unbound pointers. */
enum ScummValueKind { SCUMM_VALUE_UNSIGNED, SCUMM_VALUE_SIGNED, SCUMM_VALUE_SPAN };
typedef struct ScummChange {
 uint16_t domain, field;
 uint32_t subject, source_id, before_source_id, after_source_id;
 uint8_t value_kind;
 bool has_object_target;
 uint8_t object_copy_kind,object_source_version,object_source_dialect,object_source_old_bundle;
 uint16_t object_slot,object_source_local_slot;
 uint32_t object_source_offset,object_source_size;
 uint64_t object_source_generation;
 char source_sha256[65], before_source_sha256[65], after_source_sha256[65];
 char before_content_sha256[65],after_content_sha256[65];
 uint16_t before_text_slot,after_text_slot;
 uint64_t before_text_slot_generation,after_text_slot_generation;
 uint32_t before_span, after_span, before_size, after_size;
 uint64_t before, after;
 int64_t before_signed, after_signed;
} ScummChange;
typedef struct ScummTxnTransfer {
 uint32_t active_source_id, caller_source_id;
 uint16_t active_slot, caller_slot;
 uint64_t active_generation, caller_generation;
 uint32_t active_pc, caller_pc;
 uint8_t active_source_kind, caller_source_kind, has_active, has_caller;
 uint8_t active_cpu_status, active_slot_status, active_has_slot, active_runnable;
 char active_code_sha256[65], caller_code_sha256[65];
} ScummTxnTransfer;
typedef struct ScummTxnRecord {
 ScummTxnIdentity identity;
 ScummTxnTransfer transfer;
 ScummChange change;
 uint64_t sequence, generation, scene_total, scene_staged, scene_stored;
 uint32_t selected_mask, scene_ordinal;
 uint8_t channel, scene_truncated;
} ScummTxnRecord;
typedef struct ScummTxnBatch {
 ScummTxnIdentity identity;
 ScummTxnTransfer transfer;
 ScummChange *changes;
 size_t capacity, count, total;
 unsigned mask;
} ScummTxnBatch;
typedef struct ScummTxnJournal {
 ScummTxnRecord *records;
 size_t capacity, count;
 uint64_t epoch, generation, sequence, eligible[2], stored[2], dropped[2];
 bool exhausted; /* Counters are a lower bound after exhaustion until clear. */
} ScummTxnJournal;
bool scumm_txn_begin(ScummTxnBatch *batch, unsigned mask,
                     const ScummTxnIdentity *identity,
                     ScummChange *storage, size_t capacity);
bool scumm_txn_change(ScummTxnBatch *batch, const ScummChange *change);
/* False means observation is exhausted or invalid; callers must never roll
 * back or change architectural execution on this observer-only result. */
bool scumm_txn_commit(ScummTxnJournal *journal, const ScummTxnBatch *batch);
bool scumm_txn_clear(ScummTxnJournal *journal);
#endif
