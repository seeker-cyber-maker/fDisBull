/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ACTOR_GEOMETRY_CONTEXT_H
#define FDISBULL_ACTOR_GEOMETRY_CONTEXT_H
#include "actor_geometry.h"
#include "full_resource_logic.h"
typedef struct ActorGeometryContext {
    uint8_t room;uint16_t resource_id,box_count;uint32_t resource_view_id;
    uint64_t room_generation,resource_generation;char resource_sha256[65];
    uint8_t flags[255],initial_flags[255];
} ActorGeometryContext;
/* v1 snapshot: version byte, room byte, LE16 resource ID, LE32 resource view,
 * LE64 room/resource generation, 64-byte hex SHA, LE16 count, current flags. */
size_t actor_geometry_context_snapshot_size(const ActorGeometryContext *context);
bool actor_geometry_context_snapshot_encode(const ActorGeometryContext *context,uint8_t *out,size_t size);
/* Synchronous staged v1/v2 walk through the actual admitted room. Input vars supply
 * source-bound player classification (VAR_EGO and VAR42/43); inputs use an
 * explicit two's-complement signed16 conversion matching early Point storage.
 * The CPU validates
 * instruction/source/slot before calling. No external adjusted point is used. */
ActorLogicStatus actor_geometry_walk(ActorLogicState *state,const ActorGeometryContext *context,
    const ActorLogicRequest *request,const FullResourceEntry *resource,
    ActorGeometryVerifyRoom verify,void *verify_opaque,const int32_t *vars,size_t var_count,
    ActorGeometryGame game,ActorLogicResult *result);
#endif
