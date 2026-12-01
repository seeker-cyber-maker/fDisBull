/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ROOM_START_PHASE_H
#define FDISBULL_ROOM_START_PHASE_H
#include "room_stop_talk.h"
#include "room_lifecycle.h"
typedef struct {RoomStopTalkPlan stop;RoomAmigaFadePlan fade;} RoomStartPlan;
typedef enum {ROOM_START_READY,ROOM_START_STOP_REQUIRED,ROOM_START_FADE_REQUIRED,ROOM_START_STALE} RoomStartStatus;
RoomStartStatus room_start_plan(const RoomStopTalkRequest *,const RoomOwnedContext *,const RoomOwnedRequest *,RoomStopTalkVerify,AudioTalkVerify,RoomOwnedVerify,void *,RoomStartPlan *);
RoomStartStatus room_start_ready(const RoomStopTalkRequest *,const RoomOwnedContext *,const RoomOwnedRequest *,RoomStopTalkVerify,AudioTalkVerify,RoomOwnedVerify,void *,const RoomStartPlan *);
/* Apply only after all phase/continuation checks succeed while the CPU owns
 * the dispatch boundary. Later source phases may remain pending. */
void room_start_apply(DialogContext *,AudioTalkState *,RoomOwnedContext *,const RoomStartPlan *);
#endif
