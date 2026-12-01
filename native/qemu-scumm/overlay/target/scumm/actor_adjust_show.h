/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ACTOR_ADJUST_SHOW_H
#define FDISBULL_ACTOR_ADJUST_SHOW_H
#include "actor_geometry_context.h"
#include "actor_costume_live.h"
typedef struct ActorShowScale { uint8_t x,y; } ActorShowScale;
typedef struct ActorShowScaleContext { size_t count; ActorShowScale *current,*initial; } ActorShowScaleContext;
typedef enum ActorShowAdjustStatus { ASA_OK, ASA_INVALID, ASA_NEED_WALK_SCRIPT, ASA_NEED_PLAYER } ActorShowAdjustStatus;
typedef enum ActorShowAdjustField { ASAF_X,ASAF_Y,ASAF_DEST_BOX,ASAF_WALKBOX,ASAF_SCALE_X,ASAF_SCALE_Y,ASAF_DEST_X,ASAF_MOVING,ASAF_SOUND_COUNTER,ASAF_SOUND_POS,ASAF_TARGET_FACING } ActorShowAdjustField;
typedef struct ActorShowAdjustDelta { ActorShowAdjustField field; int32_t before,after; } ActorShowAdjustDelta;
typedef struct ActorShowAdjustResult {
 ActorShowAdjustStatus status; ActorLogicActor actor; ActorCostumeLive costume;
 ActorShowScale scale; uint8_t selected_box, delta_count; ActorShowAdjustDelta deltas[16];
} ActorShowAdjustResult;
/* Source actor.cpp:2086-2108, actor_v3 scale override 421-449. Caller
 * validates instruction, source/slot generation, and feature profile. Pure
 * staging: supplied states are never modified. A nonzero walk script requires
 * scheduler stop semantics and is deliberately not acknowledged here. */
ActorShowAdjustResult actor_show_adjust(const ActorLogicState *state,
 const ActorCostumeContext *costumes, const ActorGeometryContext *geometry,
 const ActorLogicSource *source, unsigned version, unsigned actor_id,
 uint64_t epoch, uint64_t generation, uint16_t walk_script, bool enhancements_disabled, bool capture_history,
 ActorShowScale scale, const FullResourceEntry *room,
 ActorGeometryVerifyRoom verify, void *opaque, const int32_t *vars,
 size_t var_count, ActorGeometryGame game);
#endif
