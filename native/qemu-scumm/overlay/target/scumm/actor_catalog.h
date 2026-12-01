/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDB_SCUMM_ACTOR_CATALOG_H
#define FDB_SCUMM_ACTOR_CATALOG_H
#include "qapi/error.h"
#include "qobject/qdict.h"
#include "full_actor.h"
#include "actor_name.h"
bool scumm_actor_catalog_load(const QDict *catalog,unsigned version,unsigned dialect,
                              const char *catalog_hash,FullActor *actor,bool *enabled,uint16_t **palette,uint16_t **initial_palette,size_t *palette_count,ActorNameEntry **names,uint8_t **stand_frames,uint16_t **walk_scripts,Error **errp);
#endif
