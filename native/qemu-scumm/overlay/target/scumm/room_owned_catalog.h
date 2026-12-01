/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ROOM_OWNED_CATALOG_H
#define FDISBULL_ROOM_OWNED_CATALOG_H
#include "qapi/error.h"
#include "qobject/qdict.h"
#include "full_actor.h"
#include "room_lifecycle.h"
/* On failure *out is untouched. Caller retains actor for context lifetime. */
bool room_owned_catalog_admit(const QDict *,FullActor *,const char [65],uint64_t,RoomOwnedContext **,Error **);
void room_owned_catalog_free(RoomOwnedContext *);
#endif
