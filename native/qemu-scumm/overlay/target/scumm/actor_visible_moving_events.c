/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "actor_visible_moving_events.h"
#include <string.h>
static bool hash_ok(const char *s){if(!s||s[64])return false;for(unsigned i=0;i<64;i++)if(!((s[i]>='0'&&s[i]<='9')||(s[i]>='a'&&s[i]<='f')))return false;return true;}
static void change(ScummTxnBatch *b,unsigned domain,unsigned field,unsigned subject,int64_t before,int64_t after,
 bool sign,uint32_t source,const char *hash){if(before==after)return;ScummChange c={.domain=domain,.field=field,.subject=subject,
 .source_id=source,.value_kind=sign?SCUMM_VALUE_SIGNED:SCUMM_VALUE_UNSIGNED};memcpy(c.source_sha256,hash,65);
 if(sign){c.before_signed=before;c.after_signed=after;}else{c.before=(uint64_t)before;c.after=(uint64_t)after;}scumm_txn_change(b,&c);}
static void animation(ScummTxnBatch *b,unsigned actor,const ActorCostumeBridgeResult *r,uint32_t source,const char *hash,bool resident,uint32_t subject){
 if(r->status!=ACB_CHANGED)return;
 change(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_COSTUME_ANIM_PROGRESS,actor,r->before.anim_progress,r->after.anim_progress,false,source,hash);
 change(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_NEED_REDRAW,actor,r->redraw_before,r->redraw_after,false,source,hash);
 change(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_COSTUME_ANIM_COUNTER,actor,r->before.data.anim_counter,r->after.data.anim_counter,false,source,hash);
 if(resident)change(b,SCUMM_CHANGE_RESOURCE,SCUMM_RESOURCE_FULL_RESIDENT,subject,0,1,false,source,hash);
 for(unsigned t=0;t<r->trace_count;t++){
  const ActorCostumeLive *a=&r->trace[t].before,*z=&r->trace[t].after;uint16_t stopped=a->data.stopped;
  for(unsigned i=0;i<16;i++){unsigned subject=(actor<<8)|i;uint16_t bit=(uint16_t)(1u<<i),next=(stopped&~bit)|(z->data.stopped&bit);
   change(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_COSTUME_STOPPED,actor,stopped,next,false,source,hash);stopped=next;
   change(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_COSTUME_ANIM_TYPE,subject,a->data.anim_type[i],z->data.anim_type[i],false,source,hash);
   change(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_COSTUME_CURRENT,subject,a->data.current[i],z->data.current[i],false,source,hash);
   change(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_COSTUME_START,subject,a->data.start[i],z->data.start[i],false,source,hash);
   change(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_COSTUME_END,subject,a->data.end[i],z->data.end[i],false,source,hash);
   change(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_COSTUME_FRAME,subject,a->data.frame[i],z->data.frame[i],false,source,hash);
  }
  change(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_COSTUME_FRAME_BYTE,actor,a->frame_byte,z->frame_byte,false,source,hash);
 }
}
bool actor_visible_moving_events(ScummTxnBatch *b,const ActorVisibleMovingResult *r,unsigned actor,const char cat[65],
 uint32_t old_view,uint32_t old_subject,const char old_hash[65],bool old_resident,
 uint32_t new_view,uint32_t new_subject,const char new_hash[65],bool new_resident){
 if(!b||!r||r->status!=AVM_OK||!r->history_captured||!hash_ok(cat)||actor>255||
    r->old_animation.request.actor_id!=actor||r->old_animation.trace_count>1||r->old_animation.ordered_history_unavailable||
    (r->old_animation.status==ACB_CHANGED&&r->old_animation.trace_count!=1)||
    (old_resident&&!r->old_animation.resource_used)||
    (r->old_animation.resource_used&&(old_view<=(1u<<29)-1||old_subject!=r->old_animation.request.costume_id||!hash_ok(old_hash)||memcmp(r->old_animation.request.resource_sha256,old_hash,65))))return false;
 ScummTxnBatch check={0};
 if(r->room_zero){
  if(r->zero_change.status!=ACV_CHANGED||r->zero_change.delta_count>128||new_resident)return false;
  for(unsigned i=0;i<r->zero_change.delta_count;i++){const ActorCostumeVisibleDelta *d=&r->zero_change.delta[i];bool array=d->field==25||(d->field>=33&&d->field<=37);
   if((array?(d->subject>>8):d->subject)!=actor||(array&&d->field!=25&&(d->subject&255)>=16))return false;}
 }else if(!actor_visible_events(&check,&r->rest,actor,cat,new_view,new_subject,new_hash,new_resident))return false;
 change(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_COSTUME_NEEDS_INIT,actor,r->needs_init_before,1,false,0,cat);
 change(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_MOVING,actor,r->before_stop.moving,r->after_stop.moving,true,0,cat);
 animation(b,actor,&r->old_animation,old_view,old_hash,old_resident,old_subject);
 if(r->room_zero){for(unsigned i=0;i<r->zero_change.delta_count;i++){const ActorCostumeVisibleDelta *d=&r->zero_change.delta[i];change(b,SCUMM_CHANGE_ACTOR,d->field,d->subject,d->before,d->after,false,0,cat);}return true;}
 return actor_visible_events(b,&r->rest,actor,cat,new_view,new_subject,new_hash,new_resident);
}
