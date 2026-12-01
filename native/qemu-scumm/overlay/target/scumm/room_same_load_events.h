/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ROOM_SAME_LOAD_EVENTS_H
#define FDISBULL_ROOM_SAME_LOAD_EVENTS_H
#include "room_same_load.h"
#include "transaction.h"
/* Called after commit; a false return means incomplete observer evidence. */
bool room_same_load_events(ScummTxnBatch *,const RoomOwnedContext *,const RoomSameLoadPlan *);
#endif
