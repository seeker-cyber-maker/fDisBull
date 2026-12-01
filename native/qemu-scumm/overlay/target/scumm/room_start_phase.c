/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "room_start_phase.h"
#include <string.h>
RoomStartStatus room_start_plan(const RoomStopTalkRequest *stop,const RoomOwnedContext *room,const RoomOwnedRequest *source,RoomStopTalkVerify verify,AudioTalkVerify av,RoomOwnedVerify rv,void *opaque,RoomStartPlan *out){
 if(!stop||!room||!source||!out||!verify||!av||!rv)return ROOM_START_STALE;
 RoomStartPlan plan={0};RoomStopTalkStatus a=room_stop_talk_plan(stop,verify,av,opaque,&plan.stop);if(a!=RST_READY)return ROOM_START_STOP_REQUIRED;
 RoomOwnedStatus b=room_amiga_fade_plan(room,source,rv,opaque,&plan.fade);if(b!=ROOM_OWNED_OK)return ROOM_START_FADE_REQUIRED;
 *out=plan;return ROOM_START_READY;
}
RoomStartStatus room_start_ready(const RoomStopTalkRequest *stop,const RoomOwnedContext *room,const RoomOwnedRequest *source,RoomStopTalkVerify verify,AudioTalkVerify av,RoomOwnedVerify rv,void *opaque,const RoomStartPlan *expected){
 if(!expected)return ROOM_START_STALE;RoomStartPlan current;RoomStartStatus status=room_start_plan(stop,room,source,verify,av,rv,opaque,&current);
 if(status!=ROOM_START_READY)return status;return memcmp(&current,expected,sizeof current)?ROOM_START_STALE:ROOM_START_READY;
}
void room_start_apply(DialogContext *dialog,AudioTalkState *speech,RoomOwnedContext *room,const RoomStartPlan *plan){
 room_stop_talk_apply(dialog,speech,&plan->stop);room->current=plan->fade.after;room->generation++;
}
