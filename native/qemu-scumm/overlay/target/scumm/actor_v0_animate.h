/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ACTOR_V0_ANIMATE_H
#define FDISBULL_ACTOR_V0_ANIMATE_H
#include "actor_v0_context.h"
typedef enum ActorV0AnimateStatus { V0A_READY,V0A_INVALID,V0A_NEED_ROOM,V0A_NEED_WALK_SCRIPT,V0A_NEED_RESOURCE,V0A_BAD_RESOURCE,V0A_CAPACITY } ActorV0AnimateStatus;
typedef enum ActorV0AnimateField { V0A_REPEAT,V0A_SPEAKING,V0A_MOVING,V0A_NEW_COMMAND,V0A_FACING } ActorV0AnimateField;
typedef struct ActorV0AnimateDelta {ActorV0AnimateField field;int32_t before,after;} ActorV0AnimateDelta;
typedef struct ActorV0AnimateRequest {ActorLogicSource source;uint64_t reset_epoch,actor_generation;int32_t actor_id,animation;uint8_t repeat_byte;uint16_t walk_script;} ActorV0AnimateRequest;
typedef struct ActorV0AnimateResult {
 ActorV0AnimateStatus status;ActorV0AnimateRequest request;ActorLogicActor actor;ActorV0Extra extra;
 ActorV0CostumeResult costume;bool costume_called,history_captured;uint8_t delta_count;ActorV0AnimateDelta deltas[8];
} ActorV0AnimateResult;
/* Pinned script_v0.cpp:703–732, actor.cpp:482–493,1625–1647,4361–4399.
 * Caller authenticates v0 Classic decoded instruction/source/slot and the
 * resource registry, and commits both results only on READY after revalidating
 * epoch, actor generation and checkpoint. No renderer/tick is claimed. */
ActorV0AnimateResult actor_v0_animate_stage(const ActorLogicState *state,const ActorV0Context *context,
 const ActorV0AnimateRequest *request,const FullResourceEntry *costume,ActorV0VerifyResource verify,bool capture_history);
#endif
