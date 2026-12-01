/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_ACTOR_SNAPSHOT_V2_H
#define FDISBULL_SCUMM_ACTOR_SNAPSHOT_V2_H
#include "full_actor.h"
/* Snapshot v2 retains v1 prefix/record ordering, changes prefix byte to 2,
 * and inserts the high costume byte immediately after its low byte. 12-byte
 * prefix + 41 bytes/actor. Caller supplies full-width costume values from
 * the same checkpoint, exactly one per actor; values must match actor state.
 * Catalog must explicitly opt in; v1 encoding and consumers stay unchanged. */
size_t actor_snapshot_v2_size(const FullActor *actor);
bool actor_snapshot_v2_encode(const FullActor *actor,const uint16_t *costumes,size_t count,
                              uint8_t *out,size_t capacity);
#endif
