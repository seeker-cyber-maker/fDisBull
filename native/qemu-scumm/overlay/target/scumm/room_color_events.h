/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ROOM_COLOR_EVENTS_H
#define FDISBULL_ROOM_COLOR_EVENTS_H
#include "room_color_ops.h"
#include "transaction.h"
/* Call after successful commit; validate entire state before any batch writes. */
bool room_color_events(ScummTxnBatch *,const RoomOwnedContext *,const RoomColorPlan *);
#endif
