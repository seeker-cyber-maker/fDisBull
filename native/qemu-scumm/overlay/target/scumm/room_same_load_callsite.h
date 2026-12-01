/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ROOM_SAME_LOAD_CALLSITE_H
#define FDISBULL_ROOM_SAME_LOAD_CALLSITE_H
#include "room_same_load.h"
#include "full_runtime.h"
typedef struct RoomSameLoadCpuCallsite {
 const ScummFullState *full;const ScummState *cpu;const uint8_t *code;size_t size;
 unsigned version,dialect;
} RoomSameLoadCpuCallsite;
bool room_same_load_cpu_validate(const RoomSameLoadRequest *,const ActorLogicState *,const RoomOwnedContext *,void *);
#endif
