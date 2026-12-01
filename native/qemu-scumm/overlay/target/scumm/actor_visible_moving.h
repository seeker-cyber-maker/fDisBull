/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ACTOR_VISIBLE_MOVING_H
#define FDISBULL_ACTOR_VISIBLE_MOVING_H
#include "actor_visible_pipeline.h"
typedef enum ActorVisibleMovingStatus { AVM_OK,AVM_INVALID,AVM_NEED_WALK_SCRIPT,AVM_BAD_FRAME,AVM_OLD_ASSET_PENDING,AVM_NEW_STAGE_PENDING,AVM_CAPACITY } ActorVisibleMovingStatus;
typedef struct ActorVisibleMovingResult {ActorVisibleMovingStatus status;ActorLogicActor before_stop,after_stop;ActorCostumeBridgeResult old_animation;bool needs_init_before,history_captured,room_zero;ActorCostumeVisibleResult zero_change;ActorLogicActor zero_actor;ActorCostumeLive zero_costume;ActorCostumePresentation zero_presentation;uint16_t zero_palette[256];ActorVisiblePipelineResult rest;} ActorVisibleMovingResult;
/* Stages moving hide: stop walking, old stand animation, then nonmoving
 * hide/assign/show. Old and new asset identities remain separate. */
ActorVisibleMovingResult actor_visible_moving(const ActorLogicState *,const ActorCostumeContext *,const ActorCostumePresentation *,size_t,
 const ActorGeometryContext *,const ActorLogicSource *,unsigned,unsigned,int32_t,uint64_t,uint64_t,uint16_t,bool,bool,
 ActorShowScale,const uint16_t *,size_t,const FullResourceEntry *,ActorGeometryVerifyRoom,void *,const int32_t *,size_t,
 ActorGeometryGame,const FullResourceEntry *,ActorCostumeHashVerifier,const FullResourceEntry *,ActorCostumeHashVerifier,const ActorShowFrames *);
#endif
