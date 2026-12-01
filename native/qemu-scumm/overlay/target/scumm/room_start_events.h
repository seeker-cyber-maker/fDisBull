/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ROOM_START_EVENTS_H
#define FDISBULL_ROOM_START_EVENTS_H
#include "room_start_phase.h"
#include "room_continuation.h"
#include "transaction.h"
/* Stage only committed START changes in source order. No retirement credit. */
bool room_start_events(ScummTxnBatch *,const RoomStartPlan *,const RoomContinuationIdentity *,
 const DialogContext *,const AudioTalkState *,const RoomOwnedContext *);
#endif
