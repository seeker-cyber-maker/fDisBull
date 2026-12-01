/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "actor_v0_animate_events.h"
#include <string.h>
static bool hash_ok(const char *s){if(!s||s[64])return false;for(unsigned i=0;i<64;i++)if(!((s[i]>='0'&&s[i]<='9')||(s[i]>='a'&&s[i]<='f')))return false;return true;}
static void change(ScummTxnBatch *b,unsigned domain,unsigned field,unsigned subject,int64_t x,int64_t y,bool sign,uint32_t source,const char *hash){
 if(x==y)return;ScummChange c={.domain=domain,.field=field,.subject=subject,.source_id=source,.value_kind=sign?SCUMM_VALUE_SIGNED:SCUMM_VALUE_UNSIGNED};
 memcpy(c.source_sha256,hash,65);if(sign){c.before_signed=x;c.after_signed=y;}else{c.before=(uint64_t)x;c.after=(uint64_t)y;}scumm_txn_change(b,&c);
}
static void decoded(ScummTxnBatch *b,const ActorV0AnimateResult *r,unsigned actor,uint32_t source,const char *hash,bool resident,uint32_t subject){
 const ActorV0CostumeResult *d=&r->costume;
 if(resident)change(b,SCUMM_CHANGE_RESOURCE,SCUMM_RESOURCE_FULL_RESIDENT,subject,0,1,false,source,hash);
 if(d->status!=V0C_CHANGED)return;
 change(b,SCUMM_CHANGE_ACTOR,42,actor,d->before.command,d->after.command,false,source,hash);
 for(unsigned i=0;i<8;i++)if(d->updated_limb_mask&(1u<<i)){
  unsigned sub=(actor<<8)|i;
  change(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_COSTUME_FRAME,sub,d->before.channels.frame[i],d->after.channels.frame[i],false,source,hash);
  change(b,SCUMM_CHANGE_ACTOR,SCUMM_ACTOR_COSTUME_START,sub,d->before.channels.start[i],d->after.channels.start[i],false,source,hash);
  change(b,SCUMM_CHANGE_ACTOR,45,sub,d->before.flipped[i],d->after.flipped[i],false,source,hash);
  change(b,SCUMM_CHANGE_ACTOR,44,sub,d->before.repeat_new[i],d->after.repeat_new[i],true,source,hash);
 }
}
bool actor_v0_animate_events(ScummTxnBatch *b,const ActorV0AnimateResult *r,const char cat[65],uint32_t view,
 uint32_t subject,const char hash[65],bool resident){
 if(!b||!r||r->status!=V0A_READY||!r->history_captured||!hash_ok(cat)||r->request.actor_id<0||r->request.actor_id>255||
    r->delta_count>8||(resident&&(!r->costume_called||!r->costume.resource_used)))return false;
 unsigned actor=(unsigned)r->request.actor_id;
 if(r->costume_called&&(r->costume.request.actor_id!=actor||
   (r->costume.resource_used&&(view<=(1u<<29)-1||subject!=r->costume.request.costume_id||!hash_ok(hash)||memcmp(hash,r->costume.request.resource_sha256,65)))))return false;
 for(unsigned i=0;i<r->delta_count;i++)if((unsigned)r->deltas[i].field>V0A_FACING)return false;
 bool emitted=false;
 for(unsigned i=0;i<r->delta_count;i++){
  const ActorV0AnimateDelta *d=&r->deltas[i];
  if(!emitted&&d->field==V0A_FACING&&r->costume_called){decoded(b,r,actor,view,hash,resident,subject);emitted=true;}
  static const unsigned fields[]={SCUMM_ACTOR_ANIM_REPEAT,SCUMM_ACTOR_SPEAKING,SCUMM_ACTOR_MOVING,43,SCUMM_ACTOR_DIRECTION};
  bool sign=d->field!=V0A_NEW_COMMAND;
  change(b,SCUMM_CHANGE_ACTOR,fields[d->field],actor,d->before,d->after,sign,0,cat);
 }
 if(!emitted&&r->costume_called)decoded(b,r,actor,view,hash,resident,subject);
 return true;
}
