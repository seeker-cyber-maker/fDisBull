/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_FULL_ACTOR_H
#define FDISBULL_SCUMM_FULL_ACTOR_H
#include "actor_logic.h"

typedef enum FullActorGame { FULL_ACTOR_MANIAC, FULL_ACTOR_ZAK, FULL_ACTOR_OTHER } FullActorGame;
typedef struct FullActorEntry { uint16_t id; ActorLogicActor actor; } FullActorEntry;
typedef struct FullActorConfig {
    unsigned version; ActorLogicDialect dialect; FullActorGame game; bool maniac_v2_demo;
    uint8_t snapshot_version;
    char catalog_sha256[65]; size_t count; const FullActorEntry *entries;
    bool room_known,ego_known; uint8_t current_room; uint16_t ego_actor;
    uint8_t default_talk_color; bool ego_positioned;
} FullActorConfig;
typedef struct FullActor {
    ActorLogicState state; ActorLogicActor *initial; size_t capacity;
    unsigned version; ActorLogicDialect dialect; FullActorGame game; bool maniac_v2_demo;
    uint8_t snapshot_version;
    char catalog_sha256[65]; bool initial_room_known,initial_ego_known;
    uint8_t initial_room; uint16_t initial_ego;
    uint8_t initial_default_talk_color; bool initial_ego_positioned;
} FullActor;
typedef struct FullActorRequest { ActorLogicRequest actor; uint32_t source_size; } FullActorRequest;
/* Caller supplies distinct writable buffers with capacity >= count and retains
 * them for the FullActor lifetime; validates all rows before mutation. */
bool full_actor_init(FullActor *out,const FullActorConfig *config,
                     ActorLogicActor *current,ActorLogicActor *initial,size_t capacity);
/* Epoch must strictly increase; initial actor/context state is restored. */
bool full_actor_reset(FullActor *actor,uint64_t new_epoch);
/* CPU has already decoded and verified source bytes, view and handler mapping.
 * This helper checks declared catalog, profile, view, PC and epoch identities. */
ActorLogicStatus full_actor_apply(FullActor *actor,const FullActorRequest *request,ActorLogicResult *result);
/* Canonical snapshot bytes for caller's SHA-256. Format version 1: 12-byte
 * global prefix followed by 40-byte records in ascending actor ID. All integer
 * fields are little-endian, signed fields use two's-complement representations;
 * no pointers or C padding. Pending service identity is a separate envelope. */
size_t full_actor_snapshot_size(const FullActor *actor);
bool full_actor_snapshot_encode(const FullActor *actor,uint8_t *out,size_t capacity);
#endif
