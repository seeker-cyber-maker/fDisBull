/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_ACTOR_COSTUME_H
#define FDISBULL_SCUMM_ACTOR_COSTUME_H
#include "actor_logic.h"
typedef struct ActorCostumeData {
    bool needs_init; uint8_t anim_type[16]; uint16_t anim_counter;
    uint8_t sound_counter,sound_pos; uint16_t stopped;
    uint16_t current[16],start[16],end[16],frame[16];
} ActorCostumeData;
typedef enum ActorCostumeStatus { AC_CHANGED, AC_BAD_ARGUMENT, AC_BAD_ACTOR,
    AC_NEED_STATE, AC_NEED_PALETTE, AC_NEED_VISIBLE_ASSETS } ActorCostumeStatus;
typedef struct ActorCostumeResult {
    ActorCostumeStatus status; uint16_t actor_id,before,after;
    bool needs_init_before,needs_init_after; unsigned reset_palette_count;
} ActorCostumeResult;
/* Classic old-bundle, invisible actor only. Full costume animation state and
 * v2 palette must be supplied, bound by caller to the same checkpoint.
 * Visible actors are pending before any effect, until hide/show/assets exist. */
ActorCostumeResult actor_costume_set(ActorLogicState *state,unsigned version,
    unsigned dialect,bool old_bundle_no_new_costumes,int32_t actor_id,int32_t costume,ActorCostumeData *data,
    size_t count,uint16_t *palettes,size_t palette_values);
/* Separate snapshot v1: LE32 count + 151 bytes per actor, no C padding. */
size_t actor_costume_snapshot_size(size_t count);
bool actor_costume_snapshot_encode(const ActorCostumeData *data,size_t count,
                                   uint8_t *out,size_t size);
#endif
