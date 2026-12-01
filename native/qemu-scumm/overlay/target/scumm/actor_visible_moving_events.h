/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ACTOR_VISIBLE_MOVING_EVENTS_H
#define FDISBULL_ACTOR_VISIBLE_MOVING_EVENTS_H
#include "actor_visible_moving.h"
#include "actor_visible_events.h"
bool actor_visible_moving_events(ScummTxnBatch *batch,const ActorVisibleMovingResult *result,
 unsigned actor,const char catalog_sha256[65],uint32_t old_view,uint32_t old_subject,const char old_sha256[65],bool old_became_resident,
 uint32_t new_view,uint32_t new_subject,const char new_sha256[65],bool new_became_resident);
#endif
