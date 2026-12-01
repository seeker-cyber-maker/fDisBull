/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ACTOR_V0_CONTEXT_H
#define FDISBULL_ACTOR_V0_CONTEXT_H
#include "actor_v0_costume.h"
#include "actor_v0_walkqueue.h"
#include "full_resource_logic.h"
typedef struct ActorV0Extra {ActorV0CostumeState costume;ActorV0WalkQueue walk;} ActorV0Extra;
typedef struct ActorV0Context {size_t count;ActorV0Extra *current,*initial;} ActorV0Context;
/* Snapshot v1: LE32 count followed by fixed 443-byte actor records; repeat
 * input is owned by the common actor snapshot, not duplicated in this digest.
 * This is
 * a logical subset, not all v0 actor state or proof of completed movement. */
size_t actor_v0_context_snapshot_size(size_t count);
bool actor_v0_context_snapshot_encode(const ActorV0Extra *rows,size_t count,uint8_t *out,size_t size);
/* Caller validates actual instruction/source/slot at the CPU boundary. The
 * wrapper binds actor/reset/resource generation, raw SHA and current state. */
ActorV0CostumeResult actor_v0_costume_apply(ActorLogicState *actors,ActorV0Context *context,
 const ActorV0CostumeRequest *request,const FullResourceEntry *resource,ActorV0VerifyResource verify);
/* Queue failure states are returned as evidence but not committed; unsafe
 * source underflow and capacity boundaries require explicit runtime policy. */
ActorV0WalkResult actor_v0_walkqueue_apply(ActorLogicState *actors,ActorV0Context *context,
 const ActorV0WalkRequest *request,const FullResourceEntry *resource,ActorV0VerifyRoom verify);
#endif
