/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "actor_v0_animate.h"
#include <string.h>
static void delta(ActorV0AnimateResult *r,bool capture,ActorV0AnimateField f,int32_t a,int32_t b){if(capture&&a!=b)r->deltas[r->delta_count++]=(ActorV0AnimateDelta){f,a,b};}
static void hex(const uint8_t *b,char h[65]){static const char x[]="0123456789abcdef";for(unsigned i=0;i<32;i++){h[2*i]=x[b[i]>>4];h[2*i+1]=x[b[i]&15];}h[64]=0;}
ActorV0AnimateResult actor_v0_animate_stage(const ActorLogicState *s,const ActorV0Context *c,const ActorV0AnimateRequest *q,
 const FullResourceEntry *resource,ActorV0VerifyResource verify,bool capture){
 ActorV0AnimateResult r={.status=V0A_INVALID};if(!s||!c||!q)return r;r.request=*q;
 if(!s->actors||!c->current||c->count!=s->actor_count||q->actor_id<0||(size_t)q->actor_id>=c->count||
    q->reset_epoch!=s->reset_epoch||q->actor_generation!=s->actors[q->actor_id].generation||
    q->source.kind!=3||!q->source.source_id||q->source.source_id>=(1u<<29))return r;
 ActorLogicActor a=s->actors[q->actor_id];ActorV0Extra x=c->current[q->actor_id];
 int repeat=q->repeat_byte<128?q->repeat_byte:(int)q->repeat_byte-256;
 delta(&r,capture,V0A_REPEAT,a.anim_repeat,repeat);a.anim_repeat=(int8_t)repeat;
 int32_t animation=q->animation;
 if(animation==0xfd||animation==0xfe){unsigned speaking=animation==0xfe?128:0;delta(&r,capture,V0A_SPEAKING,a.speaking,speaking);a.speaking=speaking;goto ready;}
 if(!s->room_context_known){r.status=V0A_NEED_ROOM;return r;}
 if(animation==0xff){
  if(q->walk_script){r.status=V0A_NEED_WALK_SCRIPT;return r;}
  delta(&r,capture,V0A_MOVING,a.moving,2);a.moving=2;
  unsigned facing=a.facing,dir=facing>=71&&facing<=109?1:facing>=109&&facing<=251?2:facing>=251&&facing<=289?0:3;
  delta(&r,capture,V0A_REPEAT,a.anim_repeat,-1);a.anim_repeat=-1;animation=(int32_t)(4+dir);
 }
 int dir=-1;if(animation>=0&&animation<=7)dir=animation&3;
 if(a.room==s->current_room){
  uint8_t cmd=(uint8_t)(uint32_t)animation;delta(&r,capture,V0A_NEW_COMMAND,x.costume.new_command,cmd);x.costume.new_command=cmd;
  ActorV0CostumeRequest req={.source=q->source,.reset_epoch=q->reset_epoch,.actor_generation=q->actor_generation,
    .actor_id=(uint16_t)q->actor_id,.costume_id=a.costume};const uint8_t *data=NULL;size_t size=0;
  if(a.costume){if(!resource||resource->kind!=FULL_RESOURCE_COSTUME||resource->id!=a.costume||
      resource->backing!=FULL_RESOURCE_BACKING_AVAILABLE||!resource->resident||!resource->bytes){r.status=V0A_NEED_RESOURCE;return r;}
   req.resource_generation=resource->identity.generation;hex(resource->identity.sha256,req.resource_sha256);data=resource->bytes;size=resource->size;}
  x.costume.anim_repeat=a.anim_repeat;r.costume=actor_v0_costume_decode(&req,&x.costume,data,size,verify);r.costume_called=true;
  if(r.costume.status==V0C_NEED_RESOURCE){r.status=V0A_NEED_RESOURCE;return r;}
  if(r.costume.status==V0C_CAPACITY){r.status=V0A_CAPACITY;return r;}
  if(r.costume.status!=V0C_CHANGED&&r.costume.status!=V0C_NOOP){r.status=V0A_BAD_RESOURCE;return r;}
  if(r.costume.status==V0C_CHANGED)x.costume=r.costume.after;
  if(dir<0)goto ready;
 }else if(animation<4||animation>7)goto ready;
 if(dir>=0){static const uint16_t degrees[]={270,90,180,0};delta(&r,capture,V0A_FACING,a.facing,degrees[dir]);a.facing=degrees[dir];}
ready:r.actor=a;r.extra=x;r.history_captured=capture;r.status=V0A_READY;return r;
}
