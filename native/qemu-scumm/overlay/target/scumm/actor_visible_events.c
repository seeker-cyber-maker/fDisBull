/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "actor_visible_events.h"
#include "source_view.h"
#include <string.h>
static bool hash_ok(const char *s){if(!s||s[64])return false;for(unsigned i=0;i<64;i++)if(!((s[i]>='0'&&s[i]<='9')||(s[i]>='a'&&s[i]<='f')))return false;return true;}
static void change(ScummTxnBatch *b,unsigned domain,unsigned field,unsigned subject,int64_t before,int64_t after,
 bool sign,uint32_t source,const char *hash){if(before==after)return;ScummChange c={.domain=domain,.field=field,.subject=subject,
 .source_id=source,.value_kind=sign?SCUMM_VALUE_SIGNED:SCUMM_VALUE_UNSIGNED};memcpy(c.source_sha256,hash,65);
 if(sign){c.before_signed=before;c.after_signed=after;}else{c.before=(uint64_t)before;c.after=(uint64_t)after;}scumm_txn_change(b,&c);}
static void reset(ScummTxnBatch *b,unsigned actor,const ActorCostumeLive *a,const ActorCostumeLive *z,const char *cat){
#define R(f,x,y) change(b,SCUMM_CHANGE_ACTOR,f,actor,x,y,false,0,cat)
 R(SCUMM_ACTOR_COSTUME_ANIM_COUNTER,a->data.anim_counter,z->data.anim_counter);
 R(SCUMM_ACTOR_COSTUME_SOUND_COUNTER,a->data.sound_counter,z->data.sound_counter);
 R(SCUMM_ACTOR_COSTUME_SOUND_POS,a->data.sound_pos,z->data.sound_pos);
 R(SCUMM_ACTOR_COSTUME_STOPPED,a->data.stopped,z->data.stopped);
#undef R
 for(unsigned f=0;f<5;f++)for(unsigned i=0;i<16;i++){
  unsigned field=f==0?SCUMM_ACTOR_COSTUME_ANIM_TYPE:f==1?SCUMM_ACTOR_COSTUME_CURRENT:f==2?SCUMM_ACTOR_COSTUME_START:f==3?SCUMM_ACTOR_COSTUME_END:SCUMM_ACTOR_COSTUME_FRAME;
  unsigned x=f==0?a->data.anim_type[i]:f==1?a->data.current[i]:f==2?a->data.start[i]:f==3?a->data.end[i]:a->data.frame[i];
  unsigned y=f==0?z->data.anim_type[i]:f==1?z->data.current[i]:f==2?z->data.start[i]:f==3?z->data.end[i]:z->data.frame[i];
  change(b,SCUMM_CHANGE_ACTOR,field,(actor<<8)|i,x,y,false,0,cat);
 }
}
static void animation(ScummTxnBatch *b,unsigned actor,const ActorCostumeBridgeResult *r,uint32_t source,const char *hash){
 if(r->status!=ACB_CHANGED)return;
 change(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_COSTUME_ANIM_PROGRESS,actor,r->before.anim_progress,r->after.anim_progress,false,source,hash);
 change(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_NEED_REDRAW,actor,r->redraw_before,r->redraw_after,false,source,hash);
 change(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_COSTUME_ANIM_COUNTER,actor,r->before.data.anim_counter,r->after.data.anim_counter,false,source,hash);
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
bool actor_visible_events(ScummTxnBatch *b,const ActorVisiblePipelineResult *r,unsigned actor,const char cat[65],
 uint32_t resource_view,uint32_t resource_subject,const char resource_hash[65],bool resident){
 if(!b||!r||r->status!=AVP_OK||!r->history_captured||!hash_ok(cat)||actor>255||r->show.adjustment.delta_count>16||
    r->hide_assign.delta_count>128||(resident&&!r->show.resource_used)||
    (r->show.resource_used&&(resource_view<=SCUMM_VIEW_ID_MAX||!hash_ok(resource_hash)||resource_subject!=(uint16_t)r->show.actor.costume)))return false;
 for(unsigned i=0;i<3;i++)if((r->show.animations[i].resource_used && (!hash_ok(resource_hash) || memcmp(r->show.animations[i].request.resource_sha256,resource_hash,65))) || (r->show.animations[i].status==ACB_CHANGED && r->show.animations[i].request.actor_id!=actor)||r->show.animations[i].trace_count>1||r->show.animations[i].ordered_history_unavailable||
  (r->show.animations[i].status==ACB_CHANGED&&r->show.animations[i].trace_count!=1))return false;
 for(unsigned i=0;i<r->show.adjustment.delta_count;i++)if((unsigned)r->show.adjustment.deltas[i].field>ASAF_TARGET_FACING)return false;
 for(unsigned i=0;i<r->hide_assign.delta_count;i++){const ActorCostumeVisibleDelta *d=&r->hide_assign.delta[i];bool channel=(d->field>=33 && d->field<=37);if(((d->field==25||channel)?(d->subject>>8):d->subject)!=actor || (channel && (d->subject&255)>=16))return false;}
 for(unsigned i=0;i<r->hide_assign.delta_count;i++){const ActorCostumeVisibleDelta *d=&r->hide_assign.delta[i];if(d->field!=25)change(b,SCUMM_CHANGE_ACTOR,d->field,d->subject,d->before,d->after,false,0,cat);}
 static const unsigned fields[]={SCUMM_ACTOR_X,SCUMM_ACTOR_Y,SCUMM_ACTOR_WALK_DEST_BOX,41,SCUMM_ACTOR_SCALE_X,SCUMM_ACTOR_SCALE_Y,SCUMM_ACTOR_WALK_DEST_X,SCUMM_ACTOR_MOVING,SCUMM_ACTOR_COSTUME_SOUND_COUNTER,SCUMM_ACTOR_COSTUME_SOUND_POS,SCUMM_ACTOR_TARGET_FACING};
 for(unsigned i=0;i<r->show.adjustment.delta_count;i++){const ActorShowAdjustDelta *d=&r->show.adjustment.deltas[i];
  bool sign=d->field==ASAF_X||d->field==ASAF_Y||d->field==ASAF_DEST_X||d->field==ASAF_MOVING||d->field==ASAF_TARGET_FACING||d->field==ASAF_DEST_BOX;
  change(b,SCUMM_CHANGE_ACTOR,fields[d->field],actor,d->before,d->after,sign,0,cat);
 }
 if(resident)change(b,SCUMM_CHANGE_RESOURCE,SCUMM_RESOURCE_FULL_RESIDENT,resource_subject,0,1,false,resource_view,resource_hash);
 reset(b,actor,&r->show.before_reset,&r->show.after_reset,cat);
 for(unsigned i=0;i<3;i++)animation(b,actor,&r->show.animations[i],resource_view,resource_hash);
 const ActorLogicActor *a=&r->show.actor_before_final_stop,*z=&r->show.actor;
 change(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_MOVING,actor,a->moving,z->moving,true,0,cat);
 change(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_VISIBLE,actor,a->visible,z->visible,false,0,cat);
 change(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_NEED_REDRAW,actor,a->need_redraw,z->need_redraw,false,0,cat);
 for(unsigned i=0;i<r->hide_assign.delta_count;i++){const ActorCostumeVisibleDelta *d=&r->hide_assign.delta[i];if(d->field==25)change(b,SCUMM_CHANGE_ACTOR,d->field,d->subject,d->before,d->after,false,0,cat);}
 return true;
}
