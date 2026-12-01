/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "actor_geometry_context.h"
#include <limits.h>
#include <string.h>
static bool hash_ok(const char h[65]) {
 if(h[64])return false;
 for(unsigned i=0;i<64;i++)if(!((h[i]>='0'&&h[i]<='9')||(h[i]>='a'&&h[i]<='f')))return false;
 return true;
}
size_t actor_geometry_context_snapshot_size(const ActorGeometryContext *c) {
 return c&&c->box_count<=255?90+c->box_count:0;
}
static void le(uint8_t **p,uint64_t v,unsigned n){for(unsigned i=0;i<n;i++){*(*p)++=(uint8_t)v;v>>=8;}}
bool actor_geometry_context_snapshot_encode(const ActorGeometryContext *c,uint8_t *out,size_t size) {
 size_t need=actor_geometry_context_snapshot_size(c);
 if(!need||!out||size<need||!hash_ok(c->resource_sha256))return false;
 uint8_t *p=out;le(&p,1,1);le(&p,c->room,1);le(&p,c->resource_id,2);le(&p,c->resource_view_id,4);
 le(&p,c->room_generation,8);le(&p,c->resource_generation,8);memcpy(p,c->resource_sha256,64);p+=64;
 le(&p,c->box_count,2);memcpy(p,c->flags,c->box_count);p+=c->box_count;return (size_t)(p-out)==need;
}
static void hex(const uint8_t *src,char out[65]) {
 static const char chars[]="0123456789abcdef";
 for(unsigned i=0;i<32;i++){out[2*i]=chars[src[i]>>4];out[2*i+1]=chars[src[i]&15];}out[64]=0;
}
static int32_t narrow16(int32_t value) {
 uint32_t u=(uint32_t)value&65535u;return u<32768u?(int32_t)u:(int32_t)u-65536;
}
ActorLogicStatus actor_geometry_walk(ActorLogicState *state,const ActorGeometryContext *c,const ActorLogicRequest *q,
 const FullResourceEntry *resource,ActorGeometryVerifyRoom verify,void *opaque,
 const int32_t *vars,size_t n,ActorGeometryGame game,ActorLogicResult *result) {
 if(!state||!c||!q||!resource||!verify||!result||!state->actors||state->actor_count>256||
    (q->version!=1&&q->version!=2)||q->dialect!=ACTOR_LOGIC_CLASSIC||q->op!=ACTOR_LOGIC_WALK||
    q->actor_id<0||(size_t)q->actor_id>=state->actor_count||!state->room_context_known||
    state->actors[q->actor_id].room!=state->current_room||
    state->current_room!=c->room||resource->kind!=FULL_RESOURCE_ROOM||resource->id!=c->resource_id||
    state->room_generation!=c->room_generation||state->box_count!=c->box_count||
    memcmp(state->room_sha256,c->resource_sha256,65)||
    resource->backing!=FULL_RESOURCE_BACKING_AVAILABLE||!resource->resident||!resource->bytes||
    resource->identity.view_id!=c->resource_view_id||resource->identity.generation!=c->resource_generation||
    !hash_ok(c->resource_sha256))return ACTOR_LOGIC_INVALID;
 char hash[65];hex(resource->identity.sha256,hash);if(memcmp(hash,c->resource_sha256,65))return ACTOR_LOGIC_INVALID;
 ActorLogicActor copies[256];memcpy(copies,state->actors,state->actor_count*sizeof *copies);
 ActorLogicState staged=*state;staged.actors=copies;
 staged.geometry_min_x=INT16_MIN;staged.geometry_min_y=INT16_MIN;
 staged.geometry_max_x=INT16_MAX;staged.geometry_max_y=INT16_MAX;
 ActorLogicRequest normalized=*q;normalized.value=narrow16(q->value);normalized.extra=narrow16(q->extra);
 ActorLogicResult local;ActorLogicStatus status=actor_logic_apply(&staged,&normalized,&local);
 if(status!=ACTOR_LOGIC_PENDING || !(local.needs&ACTOR_NEEDS_GEOMETRY)) {
  if(status==ACTOR_LOGIC_PENDING){local.value=q->value;local.extra=q->extra;*result=local;}
  else if(status==ACTOR_LOGIC_CHANGED||status==ACTOR_LOGIC_UNCHANGED) {
   ActorLogicActor *original=state->actors;memcpy(original,copies,state->actor_count*sizeof *copies);
   staged.actors=original;*state=staged;local.value=q->value;local.extra=q->extra;*result=local;
  }
  return status;
 }
 ActorGeometryPlayerContext player={.game=game};
 if(vars&&n>0){player.ego_known=true;player.ego=vars[0];}
 if(vars&&n>43){player.range_known=true;player.range_first=vars[42];player.range_last=vars[43];}
 status=actor_geometry_commit_room(&staged,resource->bytes,resource->size,verify,opaque,
                                   c->flags,c->box_count,&player,&local);
 if(status!=ACTOR_LOGIC_CHANGED&&status!=ACTOR_LOGIC_UNCHANGED){
  if(status==ACTOR_LOGIC_PENDING){local.value=q->value;local.extra=q->extra;*result=local;}
  return status;
 }
 ActorLogicActor *original=state->actors;memcpy(original,copies,state->actor_count*sizeof *copies);
 staged.actors=original;*state=staged;local.value=q->value;local.extra=q->extra;*result=local;return status;
}
