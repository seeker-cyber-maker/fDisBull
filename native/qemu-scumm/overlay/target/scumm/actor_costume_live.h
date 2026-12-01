/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ACTOR_COSTUME_LIVE_H
#define FDISBULL_ACTOR_COSTUME_LIVE_H
#include "actor_costume.h"
typedef struct ActorCostumeLive {
    ActorCostumeData data; uint8_t anim_progress,frame_byte;
} ActorCostumeLive;
typedef struct ActorCostumeContext {
    size_t count; ActorCostumeLive *current,*initial;
    bool old_bundle_no_new_costumes;
} ActorCostumeContext;
#endif
