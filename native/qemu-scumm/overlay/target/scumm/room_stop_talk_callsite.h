/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef ROOM_STOP_TALK_CALLSITE_H
#define ROOM_STOP_TALK_CALLSITE_H
#include "room_same_load_callsite.h"
#include "room_stop_talk.h"
typedef struct {
 RoomSameLoadCpuCallsite load;
 RoomSameLoadRequest request;
} RoomStopTalkCpuCallsite;
bool room_stop_talk_cpu_verify(const RoomStopTalkRequest *,void *);
bool room_stop_talk_cpu_audio_verify(const AudioTalkRequest *,void *);
bool room_start_cpu_fade_verify(const RoomOwnedRequest *,void *);
#endif
