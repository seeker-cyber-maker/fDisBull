/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDB_SCUMM_OBJECT_POSITION_QUERY_H
#define FDB_SCUMM_OBJECT_POSITION_QUERY_H

#include "actor_logic.h"
#include "object_context.h"

typedef enum ObjectPositionAxis { OBJECT_POSITION_X=0, OBJECT_POSITION_Y=1 } ObjectPositionAxis;
typedef enum ObjectPositionStatus {
    OBJECT_POSITION_VALUE=0,
    OBJECT_POSITION_NOT_FOUND,
    OBJECT_POSITION_NEEDS_CONTEXT,
    OBJECT_POSITION_INVALID,
    OBJECT_POSITION_UNSUPPORTED
} ObjectPositionStatus;
enum ObjectPositionNeed {
    OBJECT_POSITION_NEED_ACTORS=1u<<0,
    OBJECT_POSITION_NEED_ACTOR_ROOM=1u<<1,
    OBJECT_POSITION_NEED_OBJECT_TABLE=1u<<2,
    OBJECT_POSITION_NEED_LOCAL_TABLE=1u<<3,
    OBJECT_POSITION_NEED_INVENTORY=1u<<4,
    OBJECT_POSITION_NEED_OBCD=1u<<5
};
typedef struct ObjectPositionContext {
    uint8_t version, dialect, old_bundle;
    const OIContext *objects;                 /* bound owner/state/inventory/local view */
    const ObjectContextRuntime *object_source;/* admitted current OBCD copies */
    const ActorLogicState *actors;            /* authoritative actor array and room */
} ObjectPositionContext;
typedef struct ObjectPositionResult {
    ObjectPositionStatus status;
    uint32_t needs;
    int32_t object_id, value;
    ObjectPositionAxis axis;
    OILocation location;
    uint16_t local_slot;
    uint8_t actor_result, inventory_owner_actor;
    uint32_t source_kind, source_offset, source_size;
    uint16_t source_local_slot;
    uint64_t source_view_id, source_generation;
    int32_t source_id;
    char source_sha256[OBJECT_CONTEXT_SHA256_HEX];
} ObjectPositionResult;

/* Pure implementation of the early getObjX/getObjY query. Caller supplies
 * the currently bound object tables and actor state; local geometry is read
 * only from the matching admitted ObjectContext OBCD copy. No room, actor,
 * or object state is mutated. Profiles are v0 Classic or v1/v2 Classic
 * GF_OLD_BUNDLE; later/platform formats remain unsupported. */
ObjectPositionStatus object_position_get(const ObjectPositionContext *context,
    int32_t resolved_id, ObjectPositionAxis axis, ObjectPositionResult *result);

#endif
