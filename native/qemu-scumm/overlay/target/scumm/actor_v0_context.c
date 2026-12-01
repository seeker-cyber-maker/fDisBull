/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "actor_v0_context.h"
#include <string.h>
static void hex(const uint8_t *src,char out[65]) {
 static const char h[]="0123456789abcdef";
 for(unsigned i=0;i<32;i++){out[2*i]=h[src[i]>>4];out[2*i+1]=h[src[i]&15];}out[64]=0;
}
size_t actor_v0_context_snapshot_size(size_t n){return n>UINT32_MAX||n>(SIZE_MAX-4)/443?0:4+443*n;}
bool actor_v0_context_snapshot_encode(const ActorV0Extra *rows,size_t n,uint8_t *out,size_t size) {
 size_t need=actor_v0_context_snapshot_size(n);if(!need||!out||(n&&!rows)||size<need)return false;
 for(size_t i=0;i<n;i++)if(rows[i].walk.index>16)return false;
 for(unsigned i=0;i<4;i++)out[i]=(uint8_t)((uint32_t)n>>(8*i));
 for(size_t i=0;i<n;i++) {
  uint8_t tmp[155];if(!actor_costume_snapshot_encode(&rows[i].costume.channels,1,tmp,sizeof tmp))return false;
  uint8_t *p=out+4+443*i;memcpy(p,tmp+4,151);p+=151;
  *p++=rows[i].costume.command;*p++=rows[i].costume.new_command;
  for(unsigned j=0;j<8;j++)*p++=(uint8_t)rows[i].costume.repeat_new[j];
  for(unsigned j=0;j<8;j++)*p++=rows[i].costume.flipped[j];
  memcpy(p,rows[i].walk.queue,16);p+=16;*p++=rows[i].walk.index;
  memcpy(p,rows[i].walk.history,rows[i].walk.history_count);
  memset(p+rows[i].walk.history_count,0,255-rows[i].walk.history_count);p+=255;
  *p++=rows[i].walk.history_count;*p++=rows[i].walk.new_box_entered;
  if((size_t)(p-(out+4+443*i))!=443)return false;
 }return true;
}
ActorV0CostumeResult actor_v0_costume_apply(ActorLogicState *s,ActorV0Context *c,const ActorV0CostumeRequest *q,
 const FullResourceEntry *resource,ActorV0VerifyResource verify) {
 ActorV0CostumeResult r={.status=V0C_INVALID};if(!s||!c||!q)return r;r.request=*q;
 if(!s->actors||!c->current||c->count!=s->actor_count||q->actor_id>=c->count||
    q->reset_epoch!=s->reset_epoch||q->actor_generation!=s->actors[q->actor_id].generation||
    q->costume_id!=s->actors[q->actor_id].costume)return r;
 const uint8_t *bytes=NULL;size_t size=0;
 if(q->costume_id){
  if(!resource||resource->kind!=FULL_RESOURCE_COSTUME||resource->id!=q->costume_id||
     resource->backing!=FULL_RESOURCE_BACKING_AVAILABLE||!resource->resident||!resource->bytes){r.status=V0C_NEED_RESOURCE;return r;}
  char hash[65];hex(resource->identity.sha256,hash);
  if(resource->identity.generation!=q->resource_generation||memcmp(hash,q->resource_sha256,65))return r;
  bytes=resource->bytes;size=resource->size;
 }
 ActorV0CostumeState input=c->current[q->actor_id].costume;
 input.anim_repeat=s->actors[q->actor_id].anim_repeat;
 r=actor_v0_costume_decode(q,&input,bytes,size,verify);
 if(r.status==V0C_CHANGED)c->current[q->actor_id].costume=r.after;
 return r;
}
ActorV0WalkResult actor_v0_walkqueue_apply(ActorLogicState *s,ActorV0Context *c,const ActorV0WalkRequest *q,
 const FullResourceEntry *resource,ActorV0VerifyRoom verify) {
 ActorV0WalkResult r={.status=V0W_INVALID};if(!s||!c||!q)return r;r.request=*q;
 if(!s->actors||!c->current||c->count!=s->actor_count||q->actor_id>=c->count||
    q->reset_epoch!=s->reset_epoch||q->actor_generation!=s->actors[q->actor_id].generation||
    q->current_box!=s->actors[q->actor_id].walkbox||q->destination_box!=s->actors[q->actor_id].walk_dest_box||
    !s->room_context_known||q->room!=s->current_room||q->room_generation!=s->room_generation||
    memcmp(q->room_sha256,s->room_sha256,65))return r;
 if(!resource||resource->kind!=FULL_RESOURCE_ROOM||resource->id!=q->room||
    resource->backing!=FULL_RESOURCE_BACKING_AVAILABLE||!resource->resident||!resource->bytes){r.status=V0W_MISSING_RESOURCE;return r;}
 char hash[65];hex(resource->identity.sha256,hash);
 if(resource->identity.generation!=q->resource_generation||memcmp(hash,q->room_sha256,65))return r;
 r=actor_v0_walkqueue(q,&c->current[q->actor_id].walk,resource->bytes,resource->size,verify);
 if(r.status==V0W_FOUND)c->current[q->actor_id].walk=r.after;
 return r;
}
