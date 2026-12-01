/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ACTOR_ELEVATION_CATALOG_H
#define FDISBULL_ACTOR_ELEVATION_CATALOG_H
#include "qapi/error.h"
#include "qobject/qdict.h"
#include "full_actor.h"
#include "actor_elevation_context.h"
bool actor_elevation_catalog_admit(const QDict *,FullActor *,const char [65],uint64_t,ActorElevationContext **,Error **);
void actor_elevation_catalog_free(ActorElevationContext *);
#endif
