/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ACTOR_GEOMETRY_CATALOG_H
#define FDISBULL_ACTOR_GEOMETRY_CATALOG_H
#include "qapi/error.h"
#include "qobject/qdict.h"
#include "full_actor.h"
#include "full_resource_runtime.h"
#include "actor_geometry_context.h"
/* actor_context.geometry has room_id, resource_id and room_generation.
 * V1/V2 classic, current room 1..127, direct room resource identity only. All
 * initial mutable box flags derive from the verified resource bytes. */
bool actor_geometry_catalog_admit(const QDict *actor_context,const FullActor *actor,
 const FullResourceRuntime *resources,ActorGeometryVerifyRoom verify,void *opaque,
 ActorGeometryContext **out,Error **errp);
#endif
