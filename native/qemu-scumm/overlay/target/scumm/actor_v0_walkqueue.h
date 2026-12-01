/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ACTOR_V0_WALKQUEUE_H
#define FDISBULL_ACTOR_V0_WALKQUEUE_H
#include "actor_logic.h"
typedef struct ActorV0WalkQueue {
 uint8_t queue[16],index,history[255],history_count;bool new_box_entered;
} ActorV0WalkQueue;
typedef struct ActorV0WalkRequest {
 ActorLogicSource source;uint64_t reset_epoch,actor_generation,room_generation,resource_generation;
 uint16_t actor_id;uint8_t room,current_box,destination_box;char room_sha256[65];
} ActorV0WalkRequest;
typedef enum ActorV0WalkStatus { V0W_FOUND,V0W_CAPACITY,V0W_NO_ROUTE_SOURCE_UNDERFLOW,
 V0W_INVALID,V0W_MISSING_RESOURCE,V0W_HASH_MISMATCH,V0W_MALFORMED } ActorV0WalkStatus;
typedef struct ActorV0WalkResult {
 ActorV0WalkStatus status;ActorV0WalkRequest request;ActorV0WalkQueue before,after;
} ActorV0WalkResult;
typedef bool (*ActorV0VerifyRoom)(const uint8_t *,size_t,const char *);
/* Pure v0 queue preparation, exact source traversal order, raw five-byte box
 * records and ff-terminated adjacency lists. Caller must revalidate source,
 * epoch, actor/room/resource generations and before-state before commit.
 * Source's empty-stack queue[-1] access is reported, never executed. */
ActorV0WalkResult actor_v0_walkqueue(const ActorV0WalkRequest *request,const ActorV0WalkQueue *before,
 const uint8_t *room,size_t size,ActorV0VerifyRoom verify);
#endif
