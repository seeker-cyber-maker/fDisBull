/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ACTOR_COSTUME_CATALOG_H
#define FDISBULL_ACTOR_COSTUME_CATALOG_H
#include "qapi/error.h"
#include "qobject/qdict.h"
#include "full_actor.h"
#include "actor_costume_live.h"
/* Parses ordered actor_context.costume_state with explicit old-bundle flag.
 * Requires already validated actor snapshot-v2 and palette state. On failure
 * all caller state/output is unchanged; caller owns result until teardown. */
bool actor_costume_catalog_admit(const QDict *actor_context,const FullActor *actor,
    const uint16_t *palette,size_t palette_values,ActorCostumeContext **out,Error **errp);
void actor_costume_catalog_free(ActorCostumeContext *context);
/* Costume-live snapshot v2: LE32 count, each 151-byte costume-data record
 * followed by anim_progress and frame_byte. No padding or pointers. */
size_t actor_costume_live_snapshot_size(size_t count);
bool actor_costume_live_snapshot_encode(const ActorCostumeLive *rows,size_t count,uint8_t *out,size_t size);
#endif
