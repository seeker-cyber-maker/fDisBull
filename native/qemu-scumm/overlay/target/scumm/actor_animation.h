/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_ACTOR_ANIMATION_H
#define FDISBULL_SCUMM_ACTOR_ANIMATION_H
#include "actor_logic.h"
typedef enum ActorAnimationStatus { AA_CHANGED, AA_UNCHANGED, AA_INVALID,
    AA_NEED_ROOM, AA_NEED_COSTUME, AA_NEED_WALK_SCRIPT, AA_NEED_FRAME } ActorAnimationStatus;
typedef struct ActorAnimationRequest {
    ActorLogicSource source; uint64_t reset_epoch,actor_generation;
    unsigned version; ActorLogicDialect dialect; int32_t actor_id,animation;
    bool walk_script_known,stand_frame_known; uint16_t walk_script; uint8_t stand_frame;
} ActorAnimationRequest;
typedef struct ActorAnimationResult {
    ActorAnimationStatus status; ActorAnimationRequest request;
    uint8_t moving_before,moving_after;
} ActorAnimationResult;
/* V1/V2 chore 2 only. Request remains source/generation-bound on dependency
 * boundaries. Caller verifies immutable view and slot generation against CPU.
 * Other chores are left to actor_logic/asset service. */
ActorAnimationResult actor_animation_stop(ActorLogicState *state,const ActorAnimationRequest *request);
#endif
