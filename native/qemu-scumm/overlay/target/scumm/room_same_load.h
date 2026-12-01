/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ROOM_SAME_LOAD_H
#define FDISBULL_ROOM_SAME_LOAD_H
#include "room_lifecycle.h"

typedef enum RoomSameLoadStatus {
 ROOM_SAME_LOAD_READY,
 ROOM_SAME_LOAD_NEEDS_ACTOR,
 ROOM_SAME_LOAD_NEEDS_ROOM_AUTHORITY,
 ROOM_SAME_LOAD_NEEDS_ROOM_CONTEXT,
 ROOM_SAME_LOAD_TRANSITION_REQUIRED,
 ROOM_SAME_LOAD_STALE,
 ROOM_SAME_LOAD_INVALID,
 ROOM_SAME_LOAD_CAPACITY
} RoomSameLoadStatus;

typedef struct RoomSameLoadRequest {
 RoomOwnedRequest source;
 int32_t resolved_target; /* preserve the complete signed script value */
 uint8_t version,dialect,profile;
} RoomSameLoadRequest;

typedef bool (*RoomSameLoadVerify)(const RoomSameLoadRequest *,
 const ActorLogicState *,const RoomOwnedContext *,void *);

typedef struct RoomSameLoadPlan {
 RoomSameLoadRequest request;
 const ActorLogicState *actor_authority;
 const RoomOwnedContext *owned_authority;
 uint8_t actor_room;
 uint64_t actor_reset_epoch,actor_room_generation;
 uint64_t owned_epoch,owned_generation,commit_generation;
 uint8_t before_full_redraw,after_full_redraw,scene_redraw_changed;
 uint8_t snapshot[ROOM_OWNED_SNAPSHOT_SIZE];
 uint8_t ready;
} RoomSameLoadPlan;

RoomSameLoadStatus room_same_load_stage(const RoomSameLoadRequest *,
 const ActorLogicState *,const RoomOwnedContext *,RoomSameLoadVerify,void *,
 RoomSameLoadPlan *);
RoomSameLoadStatus room_same_load_replan(const RoomSameLoadPlan *,
 const RoomSameLoadRequest *,const ActorLogicState *,const RoomOwnedContext *,
 RoomSameLoadVerify,void *,RoomSameLoadPlan *);
RoomSameLoadStatus room_same_load_commit(const RoomSameLoadPlan *,
 const RoomSameLoadRequest *,const ActorLogicState *,RoomOwnedContext *,
 RoomSameLoadVerify,void *,uint8_t *scene_redraw_changed);

#endif
