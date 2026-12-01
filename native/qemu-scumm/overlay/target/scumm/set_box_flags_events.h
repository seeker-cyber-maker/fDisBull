/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SET_BOX_FLAGS_EVENTS_H
#define FDISBULL_SET_BOX_FLAGS_EVENTS_H
#include "set_box_flags.h"
#include "transaction.h"
bool box_flags_events(ScummTxnBatch *,const ActorGeometryContext *,const ActorLogicState *,const FullResourceEntry *,const BoxFlagsPlan *,BoxFlagsVerify,void *,ActorGeometryVerifyRoom,void *);
#endif
