/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_TEXT_PRINT_H
#define FDISBULL_SCUMM_TEXT_PRINT_H
#include <stdbool.h>
#include "early.h"
#include "text_logic.h"
#include "text_convert.h"
/* Source-backed, off-room actorTalk slice. All other paths are explicit gates.
 * Charset bytes are private state: external snapshots should expose a digest and
 * immutable source/span identity, never export guest text bytes by default. */
typedef enum TextPrintStatus { TP_READY,TP_NEEDS_PROFILE,TP_NEEDS_CONTROL,
 TP_NEEDS_ACTOR,TP_BAD_ACTOR,TP_NEEDS_IN_ROOM_TALK,TP_NEEDS_NARRATOR,TP_INVALID,TP_STALE,TP_CAPACITY,
 TP_NEEDS_VARIABLE,TP_BAD_VARIABLE,TP_BAD_NAME_ACTOR,TP_NAME_STALE,TP_NEEDS_NAME } TextPrintStatus;
typedef struct TextPrintState {
 uint64_t epoch,generation;uint8_t actor_to_print;
 int16_t xpos,ypos,right;bool center,overhead;
 uint8_t charset[512];bool has_source;TextLogicSource source;
 uint32_t instruction_pc,text_start,text_size;uint16_t source_slot;uint64_t source_slot_generation;
} TextPrintState;
/* plain_conversion_profile explicitly excludes Japanese/Korean translation and
 * platform/game conversion branches (e.g. Loom PCEngine), rather than
 * inferring them from Classic or from disabled optional enhancements. */
typedef struct TextPrintRequest {
 unsigned version,dialect;bool enhancements_disabled,translation_disabled,plain_conversion_profile,room_known;
 uint8_t current_room;uint16_t actor_count;const uint8_t *actor_rooms;
 uint64_t epoch,actor_generation,slot_generation;uint16_t slot;int32_t resolved_actor;uint16_t screen_width;
 const uint8_t *code;size_t code_size;TextLogicSource source;ScummInsn insn;
 const int32_t *variables;size_t variable_count;
 TextConvertExpandName expand_name;void *expand_opaque;
} TextPrintRequest;
/* Caller validates current source registry digest/view, slot generation,
 * canonical same-dispatch ScummInsn and resolved actor/ego/actor table. */
typedef bool (*TextPrintVerify)(const TextPrintRequest *,void *);
typedef struct TextPrintPlan {TextPrintStatus status;TextPrintState before,after;bool name_authority_used;char name_authority_sha256[65];} TextPrintPlan;
TextPrintStatus text_print_plan(const TextPrintState *,const TextPrintRequest *,TextPrintVerify,void *,TextPrintPlan *);
TextPrintStatus text_print_commit(TextPrintState *,const TextPrintRequest *,TextPrintVerify,void *,const TextPrintPlan *);
#endif
