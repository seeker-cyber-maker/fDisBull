/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ACTOR_SHOW_SCALE_CATALOG_H
#define FDISBULL_ACTOR_SHOW_SCALE_CATALOG_H
#include "qapi/error.h"
#include "qobject/qdict.h"
#include "actor_adjust_show.h"
bool actor_show_scale_catalog_admit(const QDict *actor_context,const ActorCostumeContext *costumes,ActorShowScaleContext **out,Error **errp);
void actor_show_scale_catalog_free(ActorShowScaleContext *context);
size_t actor_show_scale_snapshot_size(size_t count);
bool actor_show_scale_snapshot_encode(const ActorShowScale *rows,size_t count,uint8_t *out,size_t size);
#endif
