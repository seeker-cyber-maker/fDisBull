/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SET_BOX_FLAGS_H
#define FDISBULL_SET_BOX_FLAGS_H
#include "actor_geometry_context.h"
#include "early.h"
typedef enum { BOX_FLAGS_OK, BOX_FLAGS_INVALID, BOX_FLAGS_CONTEXT_REQUIRED, BOX_FLAGS_RANGE, BOX_FLAGS_STALE } BoxFlagsStatus;
typedef struct BoxFlagsRequest {uint8_t version,dialect;ScummInsn insn;const uint8_t *code;size_t code_size;int32_t resolved[SCUMM_ARG_MAX];size_t resolved_count;uint32_t view_id;uint16_t slot;uint64_t slot_generation,actor_epoch;char catalog_sha256[65],code_sha256[65];} BoxFlagsRequest;
typedef bool (*BoxFlagsVerify)(const BoxFlagsRequest *,void *);
typedef struct BoxFlagsPlan {BoxFlagsRequest request;ActorGeometryContext before;bool changed,source_noop,clamped;uint16_t index;uint8_t before_flag,after_flag;} BoxFlagsPlan;
BoxFlagsStatus box_flags_plan(const ActorGeometryContext *,const ActorLogicState *,const FullResourceEntry *,const BoxFlagsRequest *,BoxFlagsVerify,void *,ActorGeometryVerifyRoom,void *,BoxFlagsPlan *);
BoxFlagsStatus box_flags_ready(const ActorGeometryContext *,const ActorLogicState *,const FullResourceEntry *,const BoxFlagsPlan *,BoxFlagsVerify,void *,ActorGeometryVerifyRoom,void *);
/* Only immediately after ready, while all authorities remain exclusively held. */
void box_flags_apply(ActorGeometryContext *,const BoxFlagsPlan *);
#endif
