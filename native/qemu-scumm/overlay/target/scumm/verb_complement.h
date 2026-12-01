/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_VERB_COMPLEMENT_H
#define FDISBULL_VERB_COMPLEMENT_H
#include "verb_logic.h"
#include "source_view.h"
/* Source-owned fields absent from ScummVerb; no copied ID/mode/name state. */
typedef struct VerbComplementSlot {
 int16_t cur_right,cur_bottom,old_left,old_top,old_right,old_bottom,orig_left;
 uint8_t background_color;
} VerbComplementSlot;
typedef struct VerbComplement {
 ScummRuntime *runtime;ScummVerbProvenance *provenance;const ScummViewRegistry *views;
 VerbComplementSlot current[SCUMM_VERBS],initial[SCUMM_VERBS];
 uint16_t verb_mouse_over,initial_verb_mouse_over;
 uint64_t epoch,generation;uint8_t version;bool full_authority;char catalog_sha256[65];
} VerbComplement;
typedef enum VerbComplementStatus {VC_READY,VC_INVALID,VC_STALE,VC_CAPACITY,VC_NEEDS_DRAW,VC_NEEDS_HOVER,VC_NEEDS_CREATE,VC_NEEDS_NAME_SOURCE} VerbComplementStatus;
typedef struct VerbComplementRequest {ScummVerbProfile profile;ScummInsn insn;const uint8_t *code;size_t code_size;int32_t resolved[SCUMM_ARG_MAX];size_t resolved_count;uint64_t epoch,generation,slot_generation;uint32_t view_id,slot;char catalog_sha256[65],code_sha256[65];} VerbComplementRequest;
typedef struct VerbComplementPlan {VerbComplementRequest request;ScummVerbPlan verb;VerbComplementSlot before;uint16_t mouse_over;uint8_t user_state;uint64_t revision;uint8_t draw_calls,hover_calls;} VerbComplementPlan;
typedef bool (*VerbComplementVerify)(const VerbComplementRequest *,void *);
#define VERB_COMPLEMENT_SNAPSHOT_SIZE (4u+1u+8u+8u+64u+2u+SCUMM_VERBS*15u)
bool verb_complement_init_full(VerbComplement *,ScummRuntime *,ScummVerbProvenance *,const ScummViewRegistry *,uint8_t,const char [65],const VerbComplementSlot [SCUMM_VERBS],uint16_t,uint64_t);
bool verb_complement_init(VerbComplement *,ScummRuntime *,ScummVerbProvenance *,const ScummViewRegistry *,uint8_t,const char [65],const VerbComplementSlot [SCUMM_VERBS],uint16_t,uint64_t);
bool verb_complement_reset(VerbComplement *,uint64_t);
VerbComplementStatus verb_complement_plan(const VerbComplement *,const VerbComplementRequest *,VerbComplementVerify,void *,VerbComplementPlan *);
VerbComplementStatus verb_complement_commit(VerbComplement *,const VerbComplementRequest *,VerbComplementVerify,void *,const VerbComplementPlan *);
bool verb_complement_snapshot(const VerbComplement *,uint8_t *,size_t);
#endif
