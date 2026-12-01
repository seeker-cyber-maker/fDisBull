/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_ACTOR_QUERY_H
#define FDISBULL_SCUMM_ACTOR_QUERY_H
#include "actor_logic.h"

/* CPU wrapper binds this state to its catalog, active source and checkpoint.
 * Elevation is a separately versioned optional vector, not part of the v1
 * actor snapshot. Object coordinates need the object subsystem's own lookup. */
typedef enum ActorQueryOp { AQ_COSTUME, AQ_FACING, AQ_MOVING, AQ_ROOM,
    AQ_ELEVATION, AQ_WALKBOX, AQ_X, AQ_Y, AQ_SET_ELEVATION } ActorQueryOp;
typedef enum ActorQueryStatus { AQ_VALUE, AQ_CHANGED, AQ_UNCHANGED,
    AQ_BAD_ARGUMENT, AQ_BAD_ACTOR, AQ_NEED_OBJECT, AQ_NEED_CONTEXT } ActorQueryStatus;
typedef struct ActorQueryResult {
    ActorQueryStatus status; int32_t value, before; bool redraw_before, redraw_after;
    int32_t object_id;
} ActorQueryResult;
/* Version is 0..2, actor IDs are resolved full-width values. For v0, an
 * actorToObj argument must fit its asserted byte ID; no truncation is guessed.
 * set elevation follows v2's int8 conversion and marks redraw only on change. */
ActorQueryResult actor_query(ActorLogicState *state, unsigned version,
    ActorQueryOp op, int32_t actor_id, int32_t operand,
    int32_t *elevation, size_t elevation_count);
/* Optional elevation snapshot v1: LE32 count followed by signed LE32 values
 * in actor-ID order; caller hashes these bytes separately from actor snapshot. */
size_t actor_elevation_snapshot_size(size_t count);
bool actor_elevation_snapshot_encode(const int32_t *values, size_t count,
                                     uint8_t *out, size_t size);
#endif
