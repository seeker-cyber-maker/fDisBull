/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_ACTOR_LOGIC_H
#define FDISBULL_SCUMM_ACTOR_LOGIC_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef enum ActorLogicStatus { ACTOR_LOGIC_INVALID, ACTOR_LOGIC_PENDING,
    ACTOR_LOGIC_UNCHANGED, ACTOR_LOGIC_CHANGED, ACTOR_LOGIC_IGNORED } ActorLogicStatus;
typedef enum ActorLogicDialect { ACTOR_LOGIC_CLASSIC, ACTOR_LOGIC_NES, ACTOR_LOGIC_C64 } ActorLogicDialect;
typedef enum ActorLogicOp { ACTOR_LOGIC_SOUND, ACTOR_LOGIC_TALK_COLOR,
    ACTOR_LOGIC_PALETTE, ACTOR_LOGIC_COSTUME, ACTOR_LOGIC_NAME,
    ACTOR_LOGIC_ANIMATE, ACTOR_LOGIC_WALK, ACTOR_LOGIC_PLACE, ACTOR_LOGIC_FACE } ActorLogicOp;
typedef enum ActorLogicField { ACTOR_FIELD_SOUND, ACTOR_FIELD_TALK_COLOR,
    ACTOR_FIELD_DEFAULT_TALK_COLOR, ACTOR_FIELD_ANIM_REPEAT, ACTOR_FIELD_SPEAKING,
    ACTOR_FIELD_X, ACTOR_FIELD_Y, ACTOR_FIELD_FACING, ACTOR_FIELD_TARGET_FACING,
    ACTOR_FIELD_MOVING, ACTOR_FIELD_NEED_REDRAW, ACTOR_FIELD_EGO_POSITIONED,
    ACTOR_FIELD_WALK_DEST_X, ACTOR_FIELD_WALK_DEST_Y, ACTOR_FIELD_WALK_DEST_BOX,
    ACTOR_FIELD_WALK_DEST_DIR, ACTOR_FIELD_WALK_POINT3_X, ACTOR_FIELD_WALK_CURRENT_BOX } ActorLogicField;
enum ActorLogicDependency { ACTOR_NEEDS_DIALECT=1, ACTOR_NEEDS_COSTUME=2,
    ACTOR_NEEDS_GEOMETRY=4, ACTOR_NEEDS_TICKS=8, ACTOR_NEEDS_NAME=16,
    ACTOR_NEEDS_GAME_PROFILE=32, ACTOR_NEEDS_PALETTE=64, ACTOR_NEEDS_ROOM_CONTEXT=128,
    ACTOR_NEEDS_VISIBILITY=256, ACTOR_NEEDS_COORDINATE_POLICY=512, ACTOR_NEEDS_WALK_QUEUE=1024,
    ACTOR_NEEDS_FRAME=2048, ACTOR_NEEDS_WALK_SCRIPT=4096 };
typedef struct ActorLogicSource {
    uint8_t kind; /* 0 global, 1 room entry, 2 raw active, 3 full view */
    uint32_t source_id, pc; uint16_t slot; uint64_t slot_generation;
    char code_sha256[65], catalog_sha256[65];
} ActorLogicSource;
typedef struct ActorLogicActor {
    uint16_t sound; uint8_t talk_color, speaking; int8_t anim_repeat;
    int16_t x,y; uint16_t facing,target_facing; uint8_t room,moving; uint16_t costume;
    bool visible,ignore_turns,need_redraw;
    uint64_t generation; uint8_t walkbox,walk_dest_box,walk_current_box;
    int16_t walk_dest_x,walk_dest_y,walk_dest_dir,walk_point3_x;
} ActorLogicActor;
typedef struct ActorGeometryRequest {
    ActorLogicSource source; unsigned version; ActorLogicDialect dialect;
    uint64_t request_id,epoch,actor_generation,room_generation;
    uint16_t actor_id; uint8_t room; int16_t input_x,input_y;
    int16_t min_x,min_y,max_x,max_y; uint16_t box_count;
    int16_t actor_x,actor_y,prior_dest_x,prior_dest_y,prior_dest_dir,prior_point3_x;
    uint8_t actor_moving,actor_walkbox,prior_dest_box,prior_current_box;
    char room_sha256[65];
} ActorGeometryRequest;
typedef struct ActorLogicState {
    /* Indices are already identity-validated and actor_count is game-bound;
     * neither a 32-slot backing allocation nor a guessed game count suffices. */
    ActorLogicActor *actors; size_t actor_count; uint8_t default_talk_color;
    bool room_context_known,ego_context_known,ego_positioned;
    uint8_t current_room; uint16_t ego_actor;
    uint64_t reset_epoch,last_request_id,room_generation;
    char room_sha256[65]; int16_t geometry_min_x,geometry_min_y,geometry_max_x,geometry_max_y;
    uint16_t box_count; bool geometry_pending; ActorGeometryRequest geometry_request;
} ActorLogicState;
typedef struct ActorLogicRequest {
    unsigned version; ActorLogicDialect dialect; ActorLogicOp op;
    int32_t actor_id, value, extra; bool game_profile_known, maniac_v2_demo, zak_game;
    bool script_number_known; uint32_t script_number;
    uint64_t request_id,reset_epoch;
    ActorLogicSource source;
} ActorLogicRequest;
typedef struct ActorLogicDelta { ActorLogicField field; uint16_t actor_id; int before, after; } ActorLogicDelta;
typedef struct ActorLogicResult {
    ActorLogicStatus status; unsigned needs; ActorLogicSource source;
    unsigned version; ActorLogicDialect dialect; ActorLogicOp op;
    unsigned delta_count; int32_t actor_id, value, extra; ActorLogicDelta delta[8];
    uint64_t request_id,reset_epoch;
    bool followup_pending; /* e.g. a scheduled turn needs future ticks */
} ActorLogicResult;
/* Pending is an uncommitted source-bound request, never an effect acknowledgement.
 * In particular v0 non-FD/FE animation's repeat assignment is staged until
 * its animation dependency can commit atomically. The caller must perform
 * game-specific hooks, movement/animation and rendering. */
ActorLogicStatus actor_logic_apply(ActorLogicState *state, const ActorLogicRequest *request, ActorLogicResult *result);
/* Reply is an independently validated box-adjustment result. The copied
 * request identity must match the still-pending source/room/actor/epoch. */
ActorLogicStatus actor_logic_resolve_geometry(ActorLogicState *state,const ActorGeometryRequest *request,
    int32_t x,int32_t y,unsigned box,ActorLogicResult *result);
/* Invalidate pending service on reset while retaining monotonic request IDs. */
bool actor_logic_reset_pending(ActorLogicState *state,uint64_t new_epoch);
#endif
