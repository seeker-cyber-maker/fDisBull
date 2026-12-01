/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ROOM_COLOR_OPS_H
#define FDISBULL_ROOM_COLOR_OPS_H
#include "room_lifecycle.h"
/* Canonical instruction resolution and borrowed variable values are verified
 * by the caller's same-dispatch callback; this helper owns no second state. */
typedef struct RoomColorRequest {
 RoomOwnedRequest source;
 int32_t a,b; uint8_t selector;
} RoomColorRequest;
typedef bool (*RoomColorVerify)(const RoomColorRequest *,void *);
typedef enum RoomColorStatus { ROOM_COLOR_OK, ROOM_COLOR_INVALID, ROOM_COLOR_STALE, ROOM_COLOR_CAPACITY, ROOM_COLOR_INDEX_REQUIRED, ROOM_COLOR_SCROLL_DELEGATE } RoomColorStatus;
typedef struct RoomColorPlan { RoomColorRequest request; RoomOwnedState before,after; } RoomColorPlan;
RoomColorStatus room_color_plan(const RoomOwnedContext *,const RoomColorRequest *,RoomColorVerify,void *,RoomColorPlan *);
#endif
