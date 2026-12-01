/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "room_start_events.h"
#include <string.h>

static bool scalar(ScummTxnBatch *batch,unsigned domain,unsigned field,
                  int64_t before,int64_t after,bool is_signed,const char hash[65])
{
 if(before==after)return true;
 ScummChange c={.domain=domain,.field=field,.value_kind=is_signed?SCUMM_VALUE_SIGNED:SCUMM_VALUE_UNSIGNED};
 if(is_signed){c.before_signed=before;c.after_signed=after;}
 else{c.before=(uint64_t)before;c.after=(uint64_t)after;}
 memcpy(c.source_sha256,hash,65);
 return scumm_txn_change(batch,&c);
}

bool room_start_events(ScummTxnBatch *batch,const RoomStartPlan *plan,
 const RoomContinuationIdentity *parent,const DialogContext *dialog,
 const AudioTalkState *speech,const RoomOwnedContext *room)
{
 if(!batch||!plan||!parent||!dialog||!speech||!room||
    batch->identity.phase!=SCUMM_TXN_PARTIAL||!parent->id||
    batch->identity.transition_epoch!=parent->epoch||batch->identity.transition_id!=parent->id||
    batch->identity.operation_id!=parent->id||batch->identity.source_kind!=3||
    batch->identity.source_id!=parent->parent_view||batch->identity.slot!=parent->parent_slot||
    batch->identity.slot_generation!=parent->parent_generation||batch->identity.pc!=parent->parent_pc||
    batch->identity.opcode!=parent->opcode||memcmp(batch->identity.code_sha256,parent->body_sha256,65)||
    plan->fade.request.epoch!=parent->room_epoch||plan->fade.request.generation!=parent->room_generation_owned||
    plan->fade.request.source_view_id!=parent->parent_view||plan->fade.request.slot!=parent->parent_slot||
    plan->fade.request.slot_generation!=parent->parent_generation||plan->fade.request.pc!=parent->parent_pc||
    memcmp(plan->fade.request.code_sha256,parent->body_sha256,65)||
    memcmp(plan->fade.request.catalog_sha256,parent->catalog_sha256,65)||
    room->epoch!=parent->room_epoch||room->generation!=parent->room_generation_owned+1||
    memcmp(room->catalog_sha256,parent->catalog_sha256,65)||
    memcmp(&room->current,&plan->fade.after,sizeof room->current)||
    memcmp(&dialog->message,&plan->stop.after_message,sizeof dialog->message)||
    memcmp(&dialog->ui,&plan->stop.after_ui,sizeof dialog->ui)||
    memcmp(speech,&plan->stop.after_speech,sizeof *speech))return false;
 const RoomStopTalkPlan *p=&plan->stop;
 const RoomAmigaFadePlan *f=&plan->fade;
 bool ok=true;
 ok=scalar(batch,SCUMM_CHANGE_DIALOG,SCUMM_DIALOG_HAVE_MSG,p->before_message.have_msg,p->after_message.have_msg,false,parent->catalog_sha256)&&ok;
 ok=scalar(batch,SCUMM_CHANGE_DIALOG,SCUMM_DIALOG_TALK_DELAY,p->before_message.talk_delay,p->after_message.talk_delay,true,parent->catalog_sha256)&&ok;
 ok=scalar(batch,SCUMM_CHANGE_DIALOG,SCUMM_DIALOG_KEEP_TEXT,p->before_message.keep_text,p->after_message.keep_text,false,parent->catalog_sha256)&&ok;
 ok=scalar(batch,SCUMM_CHANGE_TEXT_UI,SCUMM_TEXT_UI_NEXT_LEFT,p->before_ui.next_left,p->after_ui.next_left,true,parent->catalog_sha256)&&ok;
 ok=scalar(batch,SCUMM_CHANGE_TEXT_UI,SCUMM_TEXT_UI_NEXT_TOP,p->before_ui.next_top,p->after_ui.next_top,true,parent->catalog_sha256)&&ok;
 ok=scalar(batch,SCUMM_CHANGE_ROOM,SCUMM_ROOM_DO_EFFECT,f->before.do_effect,f->after.do_effect,false,parent->catalog_sha256)&&ok;
 ok=scalar(batch,SCUMM_CHANGE_ROOM,SCUMM_ROOM_SCREEN_EFFECT_FLAG,f->before.screen_effect_flag,f->after.screen_effect_flag,false,parent->catalog_sha256)&&ok;
 ok=scalar(batch,SCUMM_CHANGE_ROOM,SCUMM_ROOM_NEW_EFFECT,f->before.new_effect,f->after.new_effect,false,parent->catalog_sha256)&&ok;
 return ok;
}
