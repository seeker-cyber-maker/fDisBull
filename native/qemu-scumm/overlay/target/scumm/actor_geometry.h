/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_ACTOR_GEOMETRY_H
#define FDISBULL_SCUMM_ACTOR_GEOMETRY_H
#include "actor_logic.h"

/* Raw v1/v2 actor coordinates (not the 8x/2x scaled getPos pixels).
 * Six normalized byte coordinates correspond to v2 box.ulx, urx, uy,
 * llx, lrx, ly. Caller must parse them from, and verify the digest of, the
 * immutable admitted room resource; a caller assertion is not authentication. */
typedef struct ActorGeometryBox { uint8_t ulx,urx,uy,llx,lrx,ly,flags; } ActorGeometryBox;
typedef struct ActorGeometryCatalog {
    uint8_t room; uint64_t room_generation; char room_sha256[65];
    const ActorGeometryBox *boxes; size_t count;
    /* Caller derives is_player from pinned Actor_v2::isPlayer: Maniac v1
     * compares actor ID to VAR_EGO; otherwise VAR42 <= ID <= VAR43. */
    bool player_context_known,is_player;
} ActorGeometryCatalog;
typedef enum ActorGeometryStatus { ACTOR_GEOMETRY_OK, ACTOR_GEOMETRY_INVALID,
    ACTOR_GEOMETRY_CONTEXT_REQUIRED, ACTOR_GEOMETRY_CAPACITY } ActorGeometryStatus;
typedef struct ActorGeometryResult {
    ActorGeometryRequest request; int16_t x,y; uint8_t box;
} ActorGeometryResult;
typedef enum ActorGeometryGame { ACTOR_GAME_UNKNOWN, ACTOR_GAME_MANIAC, ACTOR_GAME_OTHER } ActorGeometryGame;
typedef struct ActorGeometryPlayerContext {
    ActorGeometryGame game; bool ego_known,range_known; int32_t ego,range_first,range_last;
} ActorGeometryPlayerContext;
/* Pinned Actor_v2::isPlayer: Maniac v1 uses ego, otherwise VAR42..43. */
ActorGeometryStatus actor_geometry_is_player(unsigned version,uint16_t actor_id,
    const ActorGeometryPlayerContext *context,bool *is_player);
/* Version 1/2 geometry only; output stays unchanged on invalid/context failure.
 * If no box is within reference cutoff, input position and box 255 are returned. */
ActorGeometryStatus actor_geometry_adjust(const ActorGeometryRequest *request,
    const ActorGeometryCatalog *catalog,ActorGeometryResult *result);
typedef bool (*ActorGeometryVerifyRoom)(const uint8_t *bytes,size_t size,const char *sha256,void *context);
/* Normalize from an already admitted v1/v2 room, rechecking its full-resource hash
 * via caller's verifier, header, box geometry and routing matrix. Current
 * flags are supplied from the same room-generation/checkpoint by the caller;
 * initial bytes are not assumed to remain current. Neither the box buffer nor
 * catalog is changed if any validation or capacity check fails. */
ActorGeometryStatus actor_geometry_from_room(const ActorGeometryRequest *request,
    const uint8_t *room,size_t size,ActorGeometryVerifyRoom verify,void *context,
    const uint8_t *current_flags,size_t flag_count,const ActorGeometryPlayerContext *player,
    ActorGeometryBox *boxes,size_t capacity,
    ActorGeometryCatalog *catalog);
/* Runtime path derives adjustment directly from the verified room; it does
 * not accept caller-supplied adjusted points or normalized box arrays. */
ActorLogicStatus actor_geometry_commit_room(ActorLogicState *state,const uint8_t *room,size_t size,
    ActorGeometryVerifyRoom verify,void *context,const uint8_t *current_flags,size_t flag_count,
    const ActorGeometryPlayerContext *player,
    ActorLogicResult *result);
#endif
