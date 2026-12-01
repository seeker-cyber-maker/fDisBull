/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef ROOM_STOP_TALK_H
#define ROOM_STOP_TALK_H
#include "dialog_context.h"
typedef enum {RST_READY,RST_INVALID,RST_STALE,RST_SPEECH,RST_ACTOR,RST_BACKGROUND,RST_CAPACITY} RoomStopTalkStatus;
typedef struct {
 const DialogContext *dialog; const TextPrintState *text; const AudioTalkState *speech;
 const AudioHeadlessAdapter *audio; const AudioHeadlessNativeConfig *config;
 const int32_t *vars; size_t variable_count; uint8_t version,dialect,maniac;
 int32_t screen_top; AudioTalkRequest audio_request;
} RoomStopTalkRequest;
typedef struct { NarratorMessage before_message,after_message; TextUIState before_ui,after_ui;
 AudioTalkState before_speech,after_speech; int32_t talking_actor; } RoomStopTalkPlan;
typedef bool (*RoomStopTalkVerify)(const RoomStopTalkRequest *,void *);
/* The callback binds live instruction/slot, all owner epochs and screen_top. */
RoomStopTalkStatus room_stop_talk_plan(const RoomStopTalkRequest *,RoomStopTalkVerify,AudioTalkVerify,void *,RoomStopTalkPlan *);
/* After ready succeeds, a durable transition coordinator may apply this
 * source-ordered phase with its other staged owners while dispatch is owned.
 * Later phases may remain pending; this does not retire LOADROOM. */
RoomStopTalkStatus room_stop_talk_ready(const RoomStopTalkRequest *,RoomStopTalkVerify,AudioTalkVerify,void *,const RoomStopTalkPlan *);
void room_stop_talk_apply(DialogContext *,AudioTalkState *,const RoomStopTalkPlan *);
#endif
