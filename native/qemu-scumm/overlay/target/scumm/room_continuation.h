/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ROOM_CONTINUATION_H
#define FDISBULL_ROOM_CONTINUATION_H
#include "early.h"
#include <stdbool.h>
#include <stdint.h>
/* CPU-owned control state; never optional observer history or an owner copy. */
typedef enum {ROOM_CONT_NONE,ROOM_CONT_START,ROOM_CONT_EXIT,ROOM_CONT_TEARDOWN,ROOM_CONT_SETUP,ROOM_CONT_ENTRY,ROOM_CONT_GLOBAL5,ROOM_CONT_FINISH} RoomContinuationPhase;
typedef struct {
 uint64_t epoch,id,parent_generation,parent_retired,actor_epoch,room_generation,room_epoch,room_generation_owned;
 uint32_t parent_slot,parent_script,parent_view,parent_pc,parent_next,resource_id,resource_size,body_offset,body_size,entry_id,object_id;
 uint16_t parent_owner,parent_room;
 int32_t target;uint8_t version,dialect,room_profile,parent_scope,resource_kind,source_kind,object_kind,opcode,bytes[2];
 char resource_sha256[65],body_sha256[65],catalog_sha256[65];
} RoomContinuationIdentity;
typedef struct {uint64_t epoch,next_id;bool active;RoomContinuationPhase phase;RoomContinuationIdentity parent;} RoomContinuation;
typedef bool (*RoomContinuationVerify)(const RoomContinuationIdentity *,void *);
/* Reserve only after real same-dispatch verification. This does not commit a
 * phase, switch a slot, execute a child, or retire the parent instruction. */
bool room_continuation_reserve(RoomContinuation *,const RoomContinuationIdentity *,RoomContinuationVerify,void *);
bool room_continuation_parent_valid(const RoomContinuation *,RoomContinuationVerify,void *);
bool room_continuation_reset(RoomContinuation *,uint64_t epoch);
#endif
