/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ACTOR_VISIBLE_PIPELINE_H
#define FDISBULL_ACTOR_VISIBLE_PIPELINE_H
#include "actor_show_pipeline.h"
#include "actor_costume_visible.h"
typedef enum ActorVisiblePipelineStatus { AVP_OK,AVP_INVALID,AVP_NEED_MOVEMENT,AVP_SHOW_BLOCKED,AVP_CAPACITY } ActorVisiblePipelineStatus;
typedef struct ActorVisiblePipelineResult {
 ActorVisiblePipelineStatus status; bool history_captured; ActorCostumeVisibleResult hide_assign; ActorShowResult show;
 ActorCostumePresentation presentation;uint16_t palette[256];
} ActorVisiblePipelineResult;
/* Atomic nonmoving visible old-bundle setCostume with nonzero room.
 * The hide_assign trace's fields 25 (palette) are applied after show;
 * all other hide_assign fields precede show. No input is mutated. */
ActorVisiblePipelineResult actor_visible_pipeline(const ActorLogicState *state,const ActorCostumeContext *costumes,
 const ActorCostumePresentation *presentation,size_t presentation_count,const ActorGeometryContext *geometry,
 const ActorLogicSource *source,unsigned version,unsigned actor_id,int32_t new_costume,uint64_t epoch,
 uint64_t actor_generation,uint16_t walk_script,bool enhancements_disabled,bool capture,ActorShowScale scale,
 const uint16_t *palette,size_t palette_values,const FullResourceEntry *room,ActorGeometryVerifyRoom room_verify,
 void *room_opaque,const int32_t *vars,size_t var_count,ActorGeometryGame game,const FullResourceEntry *costume,
 ActorCostumeHashVerifier costume_verify,const ActorShowFrames *frames);
#endif
