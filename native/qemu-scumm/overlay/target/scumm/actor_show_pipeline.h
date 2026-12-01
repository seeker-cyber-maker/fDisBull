/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ACTOR_SHOW_PIPELINE_H
#define FDISBULL_ACTOR_SHOW_PIPELINE_H
#include "actor_adjust_show.h"
#include "actor_costume_bridge.h"
typedef enum ActorShowStatus { SHOW_OK,SHOW_INVALID,SHOW_NEED_WALK_SCRIPT,SHOW_NEED_GEOMETRY,SHOW_NEED_RESOURCE,SHOW_BAD_FRAME,SHOW_BAD_RESOURCE,SHOW_CAPACITY } ActorShowStatus;
typedef struct ActorShowFrames { uint8_t init,walk,stand,talk_start,talk_stop; } ActorShowFrames;
typedef struct ActorShowResult {
 ActorShowStatus status;ActorShowAdjustResult adjustment;ActorLogicActor actor_before_final_stop,actor;
 ActorCostumeLive before_reset,after_reset,after;ActorShowScale scale;
 ActorCostumeBridgeResult animations[3];bool resource_used;
} ActorShowResult;
/* Stages showActor only: actor must be hidden and room nonzero. An already
 * staged resident costume resource is supplied by caller, which owns resource
 * loading and scheduler/source revalidation. No shared state is mutated. */
ActorShowResult actor_show_stage(const ActorLogicState *state,const ActorCostumeContext *costumes,
 const ActorGeometryContext *geometry,const ActorLogicSource *source,unsigned version,unsigned actor_id,
 uint64_t epoch,uint64_t actor_generation,uint16_t walk_script,bool enhancements_disabled,bool capture_history,
 ActorShowScale scale,const FullResourceEntry *room,ActorGeometryVerifyRoom room_verify,void *room_opaque,
 const int32_t *vars,size_t var_count,ActorGeometryGame game,const FullResourceEntry *costume,
 ActorCostumeHashVerifier costume_verify,const ActorShowFrames *frames);
#endif
