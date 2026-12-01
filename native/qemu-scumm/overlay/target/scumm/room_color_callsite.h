/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ROOM_COLOR_CALLSITE_H
#define FDISBULL_ROOM_COLOR_CALLSITE_H
#include "room_color_ops.h"
#include "full_runtime.h"
typedef struct RoomColorCpuCallsite {
 const ScummFullState *full;const ScummState *cpu;const RoomOwnedContext *room;
 const uint8_t *code;size_t size;unsigned version,dialect;
} RoomColorCpuCallsite;
bool room_color_cpu_validate(const RoomColorRequest *,void *);
/* Replans with live instruction/vars and owned state; no mutation on failure.
 * Default selectors retire without calling this bound-context helper; scroll
 * delegates to existing camera planner. */
RoomColorStatus room_color_commit(RoomOwnedContext *,const RoomColorRequest *,const RoomColorCpuCallsite *,const RoomColorPlan *);
#endif
