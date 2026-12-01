/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ACTOR_COSTUME_VISIBLE_H
#define FDISBULL_ACTOR_COSTUME_VISIBLE_H
#include "actor_costume_live.h"
typedef struct ActorCostumePresentation {bool need_bg_reset;} ActorCostumePresentation;
typedef struct ActorCostumeVisibleDelta {uint16_t field;uint32_t subject,before,after;} ActorCostumeVisibleDelta;
typedef enum ActorCostumeVisibleStatus { ACV_CHANGED,ACV_INVALID,ACV_NEED_ROOM,ACV_NEED_MOVEMENT } ActorCostumeVisibleStatus;
typedef struct ActorCostumeVisibleResult {
 ActorCostumeVisibleStatus status;uint16_t delta_count;ActorCostumeVisibleDelta delta[128];
} ActorCostumeVisibleResult;
/* Classic v1/v2 old-bundle visible/nonmoving/current-room-zero path only.
 * CPU validates instruction/source, feature and snapshot-v2; stage and commit
 * actor, presentation, costume state and palette together. Trace preserves
 * source order when requested. No show, load, rendering or playback claimed. */
ActorCostumeVisibleResult actor_costume_visible_zero(ActorLogicState *state,ActorCostumeContext *costumes,
 ActorCostumePresentation *presentation,size_t presentation_count,unsigned version,int32_t actor_id,
 int32_t costume,uint64_t epoch,uint64_t actor_generation,uint16_t *palette,size_t palette_values,bool capture_history);
/* Separate presentation snapshot v1: LE32 count followed by one bool byte per actor. */
typedef struct ActorPresentationContext {
 size_t count;ActorCostumePresentation *current,*initial;
} ActorPresentationContext;
size_t actor_costume_presentation_snapshot_size(size_t count);
bool actor_costume_presentation_snapshot_encode(const ActorCostumePresentation *rows,size_t count,uint8_t *out,size_t size);
#endif
