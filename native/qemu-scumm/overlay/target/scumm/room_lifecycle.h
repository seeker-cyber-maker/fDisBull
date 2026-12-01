/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ROOM_LIFECYCLE_H
#define FDISBULL_ROOM_LIFECYCLE_H
#include "actor_logic.h"
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#define ROOM_MAIN_DIRTY_COUNT 81u
#define ROOM_PROFILE_CLASSIC_DOS_SMALL_HEADER_NON_HE_MANIAC_ZAK 1u
#define ROOM_PROFILE_CLASSIC_AMIGA_V2_SMALL_HEADER_NON_HE_MANIAC 2u
#define ROOM_OWNED_SNAPSHOT_SIZE 956u
#define ROOM_OWNED_SNAPSHOT_V2_SIZE 957u
/* The room number remains ActorLogicState.current_room. This context owns
 * neither actor/camera/UI/scheduler/variables nor resource usage counters. */
typedef struct RoomOwnedState {
 int32_t room_resource, room_object_count, palette_dirty_min, palette_dirty_max, palette_changed_counter;
 uint32_t entry_offset, exit_offset;
 uint8_t full_redraw, screen_effect_flag, new_effect, switch_effect, switch_effect2, shadow_present, do_effect;
 uint8_t room_palette[256], shadow_palette[256];
 uint16_t main_top[ROOM_MAIN_DIRTY_COUNT], main_bottom[ROOM_MAIN_DIRTY_COUNT];
} RoomOwnedState;
typedef struct RoomOwnedContext {
 const ActorLogicState *actors; /* borrowed; never serialized or written */
 RoomOwnedState current, initial;
 uint64_t epoch, generation;
 uint8_t version,profile;char catalog_sha256[65];
} RoomOwnedContext;
typedef struct RoomOwnedRequest {
 uint64_t epoch,generation,actor_epoch,room_generation,slot_generation;
 uint32_t source_view_id,pc,slot; uint8_t expected_room;
 char catalog_sha256[65],code_sha256[65];
} RoomOwnedRequest;
typedef enum RoomOwnedStatus {ROOM_OWNED_OK,ROOM_OWNED_INVALID,ROOM_OWNED_STALE,ROOM_OWNED_NEEDS_FADE,ROOM_OWNED_CAPACITY} RoomOwnedStatus;
/* These bits identify actual borrowed effects, not acknowledgements. An outer
 * coordinator must stage and verify them before committing any owned state. */
enum RoomBorrowedNeeds {ROOM_NEEDS_STOP_TALK=1u,ROOM_NEEDS_MAIN_CAMERA_LAST=2u,ROOM_NEEDS_EXIT_AND_SCRIPTS=4u,ROOM_NEEDS_OBJECT_NAMES=8u,ROOM_NEEDS_DRAW_QUEUE=16u,ROOM_NEEDS_SENTENCE=32u,ROOM_NEEDS_HIDE_ACTORS=64u,ROOM_NEEDS_RESOURCE_AGING=128u,ROOM_NEEDS_ROOM_VARIABLES=256u,ROOM_NEEDS_LOCAL_OBJECT_CLEAR=512u,ROOM_NEEDS_ROOM_BINDING=1024u};
typedef struct RoomOwnedPlan {RoomOwnedRequest request;RoomOwnedState before,after_fade,after_palette,after_room;uint32_t borrowed_needs;uint8_t same_room;} RoomOwnedPlan;
typedef bool (*RoomOwnedVerify)(const RoomOwnedRequest *,void *);
/* Profile is v1/v2 Classic DOS, non-HE SMALL_HEADER and early Maniac/Zak;
 * caller verifies those immutable game/platform/feature facts. */
bool room_owned_init(RoomOwnedContext *,uint8_t version,uint8_t profile,const char catalog_sha256[65],const ActorLogicState *,const RoomOwnedState *,uint64_t epoch);
bool room_owned_reset(RoomOwnedContext *,uint64_t epoch);
RoomOwnedStatus room_owned_plan_zero(const RoomOwnedContext *,const RoomOwnedRequest *,RoomOwnedVerify,void *,RoomOwnedPlan *);
/* Revalidate request/owned state and all borrowed plans in outer coordinator;
 * this helper does not itself claim or perform a complete transition. */
bool room_owned_snapshot_encode(const RoomOwnedContext *,uint8_t *,size_t);
size_t room_owned_snapshot_size(const RoomOwnedContext *);
bool room_owned_snapshot_encode_versioned(const RoomOwnedContext *,uint8_t *,size_t);
typedef struct RoomAmigaFadePlan {RoomOwnedRequest request;RoomOwnedState before,after;} RoomAmigaFadePlan;
RoomOwnedStatus room_amiga_fade_plan(const RoomOwnedContext *,const RoomOwnedRequest *,RoomOwnedVerify,void *,RoomAmigaFadePlan *);
#endif
