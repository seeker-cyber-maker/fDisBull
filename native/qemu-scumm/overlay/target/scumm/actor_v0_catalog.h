/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ACTOR_V0_CATALOG_H
#define FDISBULL_ACTOR_V0_CATALOG_H
#include "qapi/error.h"
#include "qobject/qdict.h"
#include "full_actor.h"
#include "actor_v0_context.h"
/* Explicit ordered actor_context.v0_state only. Inputs and output pointer stay
 * untouched on failure; immutable initial and writable current copies are
 * separately owned until actor_v0_catalog_free. */
bool actor_v0_catalog_admit(const QDict *actor_context,const FullActor *actor,ActorV0Context **out,Error **errp);
void actor_v0_catalog_free(ActorV0Context *context);
#endif
