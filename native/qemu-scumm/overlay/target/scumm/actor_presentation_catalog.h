/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ACTOR_PRESENTATION_CATALOG_H
#define FDISBULL_ACTOR_PRESENTATION_CATALOG_H
#include "qapi/error.h"
#include "qobject/qdict.h"
#include "actor_costume_visible.h"
bool actor_presentation_catalog_admit(const QDict *actor_context,const ActorCostumeContext *costumes,
 ActorPresentationContext **out,Error **errp);
void actor_presentation_catalog_free(ActorPresentationContext *context);
#endif
