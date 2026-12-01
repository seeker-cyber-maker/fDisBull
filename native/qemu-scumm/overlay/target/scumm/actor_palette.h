/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_ACTOR_PALETTE_H
#define FDISBULL_SCUMM_ACTOR_PALETTE_H
#include "actor_logic.h"

typedef enum ActorPaletteStatus { AP_CHANGED, AP_UNCHANGED, AP_BAD_ARGUMENT,
    AP_BAD_ACTOR, AP_BAD_INDEX, AP_NEED_TABLE } ActorPaletteStatus;
typedef struct ActorPaletteResult {
    ActorPaletteStatus status; uint16_t actor_id, index, before, after;
    bool redraw_before, redraw_after;
} ActorPaletteResult;
/* Tables contain exactly actor_count*256 uint16 values, actor-major. Caller
 * binds these separately cataloged tables to source/checkpoint. Version 1
 * uses actor ID as index; version 2 uses the decoded byte index. Every valid
 * assignment sets need_redraw, even if the entry itself is unchanged. */
ActorPaletteResult actor_palette_set(ActorLogicState *state, unsigned version,
    int32_t actor_id, int32_t index, int32_t color, uint16_t *tables, size_t values);
/* Snapshot v1: LE32 actor count followed by 256 LE16 entries per actor. */
size_t actor_palette_snapshot_size(size_t actor_count);
bool actor_palette_snapshot_encode(const uint16_t *tables, size_t actor_count,
                                   uint8_t *out, size_t size);
#endif
