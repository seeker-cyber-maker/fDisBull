/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ACTOR_ELEVATION_CONTEXT_H
#define FDISBULL_ACTOR_ELEVATION_CONTEXT_H
#include "actor_query.h"
#include "early.h"
#define ACTOR_ELEVATION_MAX 256u
/* Owns only the elevation vector; ActorLogicState owns actors and redraw. */
typedef struct ActorElevationContext {
 ActorLogicState *actors;int32_t current[ACTOR_ELEVATION_MAX],initial[ACTOR_ELEVATION_MAX];
 size_t count;uint64_t epoch,generation;uint8_t version,dialect;char catalog_sha256[65];
} ActorElevationContext;
typedef struct ActorElevationRequest {
 ActorLogicSource source;ScummInsn insn;const uint8_t *code;size_t code_size;
 uint64_t epoch,generation,actor_epoch,actor_generation;
 int32_t actor_id,operand;uint8_t set;
} ActorElevationRequest;
typedef struct ActorElevationPlan {ActorElevationRequest request;ActorQueryResult result;uint64_t actor_generation;} ActorElevationPlan;
typedef enum ActorElevationStatus {AE_READY,AE_INVALID,AE_STALE,AE_BAD_ACTOR,AE_CAPACITY} ActorElevationStatus;
typedef bool (*ActorElevationVerify)(const ActorElevationRequest *,void *);
bool actor_elevation_init(ActorElevationContext *,ActorLogicState *,uint8_t,uint8_t,const char [65],const int32_t *,size_t,uint64_t);
bool actor_elevation_reset(ActorElevationContext *,uint64_t);
ActorElevationStatus actor_elevation_plan(const ActorElevationContext *,const ActorElevationRequest *,ActorElevationVerify,void *,ActorElevationPlan *);
ActorElevationStatus actor_elevation_commit(ActorElevationContext *,const ActorElevationRequest *,ActorElevationVerify,void *,const ActorElevationPlan *);
/* Same established v1 vector format as actor_elevation_snapshot_encode:
 * LE32 actor count then signed two's-complement LE32 values. The caller binds
 * epoch, generation, catalog and actor snapshot via checkpoint metadata. */
bool actor_elevation_snapshot(const ActorElevationContext *,uint8_t *,size_t);
#endif
