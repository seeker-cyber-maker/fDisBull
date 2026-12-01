/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "actor_costume_bridge.h"
#include <string.h>
static void hex(const uint8_t *src,char out[65]) {
 static const char chars[]="0123456789abcdef";
 for(unsigned i=0;i<32;i++){out[2*i]=chars[src[i]>>4];out[2*i+1]=chars[src[i]&15];}out[64]=0;
}
ActorCostumeBridgeResult actor_costume_start(ActorLogicState *s,ActorCostumeContext *c,
 const ActorCostumeDecodeRequest *q,const FullResourceEntry *resource,ActorCostumeHashVerifier verify,bool capture_history,bool frame_resolved) {
 ActorCostumeBridgeResult r={.status=ACB_INVALID};if(!s||!c||!q)return r;r.request=*q;
 if(!s->actors||!c->current||c->count!=s->actor_count||q->actor_id>=s->actor_count||
    !c->old_bundle_no_new_costumes||!q->old_bundle_no_new_costumes||q->version<1||q->version>2||q->usemask!=0xffff||
    q->reset_epoch!=s->reset_epoch)return r;
 ActorLogicActor *a=&s->actors[q->actor_id];ActorCostumeLive *current=&c->current[q->actor_id];
 if(a->generation!=q->actor_generation||a->costume!=q->costume_id||a->facing!=q->facing)return r;
 r.before=r.after=*current;r.costume_before=r.costume_after=a->costume;
 r.redraw_before=r.redraw_after=a->need_redraw;
 if(!frame_resolved&&q->frame>=56&&q->frame<=60){r.status=ACB_NEED_FRAME;return r;}
 if(q->frame==62)return r;
 if(a->costume && !s->room_context_known){r.status=ACB_NEED_CONTEXT;return r;}
 if(!a->costume || a->room!=s->current_room){r.status=ACB_UNCHANGED;return r;}
 if(!resource||resource->kind!=FULL_RESOURCE_COSTUME||resource->id!=a->costume||
    resource->backing!=FULL_RESOURCE_BACKING_AVAILABLE||!resource->bytes){r.status=ACB_NEED_RESOURCE;return r;}
 if(!resource->resident){r.status=ACB_NEED_RESIDENCY;return r;}
 char hash[65];hex(resource->identity.sha256,hash);
 if(resource->identity.generation!=q->resource_generation || memcmp(hash,q->resource_sha256,65))return r;
 ActorCostumeLive staged=*current;staged.anim_progress=0;staged.data.anim_counter=0;
 ActorCostumeDecodeResult decoded=actor_costume_decode(q,&staged.data,resource->bytes,resource->size,verify);
 if(decoded.status==ACD_CAPACITY){r.status=ACB_CAPACITY;return r;}
 if(decoded.status!=ACD_OK&&decoded.status!=ACD_NO_ANIMATION){r.status=ACB_BAD_RESOURCE;return r;}
 ActorCostumeLive decode_before={0};if(capture_history)decode_before=staged;
 staged.data=decoded.after;staged.frame_byte=(uint8_t)q->frame;
 /* Source commit is synchronous; CPU owns and revalidates live instruction,
  * resource generation and source identity around this function call. */
 *current=staged;a->need_redraw=true;r.after=staged;r.redraw_after=true;
 r.channel_mask=decoded.channel_mask;r.resource_used=true;
 if(capture_history){r.trace_count=1;
  r.trace[0]=(ActorCostumeDecodeTrace){.frame=q->frame,.channel_mask=decoded.channel_mask,.before=decode_before,.after=staged};}
 r.status=ACB_CHANGED;return r;
}
ActorCostumeBridgeResult actor_costume_assign(ActorLogicState *s,ActorCostumeContext *c,unsigned version,
 int32_t id,int32_t value,uint64_t epoch,uint64_t generation,uint16_t *palette,size_t n) {
 ActorCostumeBridgeResult r={.status=ACB_INVALID};
 if(!s||!c||!s->actors||!c->current||c->count!=s->actor_count||id<0||(size_t)id>=c->count||
    epoch!=s->reset_epoch||s->actors[id].generation!=generation||version<1||version>2||
    !c->old_bundle_no_new_costumes||!palette||n!=c->count*256)return r;
 ActorLogicActor copy=s->actors[id];ActorCostumeLive staged=c->current[id];uint16_t colors[256];
 memcpy(colors,palette+(size_t)id*256,sizeof colors);
 ActorLogicState isolated={.actors=&copy,.actor_count=1};
 ActorCostumeResult result=actor_costume_set(&isolated,version,0,true,0,value,&staged.data,1,colors,256);
 if(result.status==AC_NEED_VISIBLE_ASSETS){r.status=ACB_NEED_VISIBLE;return r;}
 if(result.status!=AC_CHANGED)return r;
 r.before=c->current[id];r.after=staged;r.costume_before=s->actors[id].costume;r.costume_after=copy.costume;
 r.redraw_before=s->actors[id].need_redraw;r.redraw_after=copy.need_redraw;
 s->actors[id]=copy;c->current[id]=staged;memcpy(palette+(size_t)id*256,colors,sizeof colors);
 r.status=ACB_CHANGED;return r;
}
ActorCostumeBridgeResult actor_costume_direction(ActorLogicState *s,ActorCostumeContext *c,
 const ActorCostumeDecodeRequest *q,const FullResourceEntry *resource,ActorCostumeHashVerifier verify,bool capture_history) {
 ActorCostumeBridgeResult r={.status=ACB_INVALID};if(!s||!c||!q)return r;r.request=*q;
 if(!s->actors||!c->current||c->count!=s->actor_count||q->actor_id>=s->actor_count||
    !c->old_bundle_no_new_costumes||!q->old_bundle_no_new_costumes||q->version<1||q->version>2||
    q->usemask!=0xffff||q->facing>=360||q->reset_epoch!=s->reset_epoch)return r;
 ActorLogicActor *a=&s->actors[q->actor_id];ActorCostumeLive *live=&c->current[q->actor_id];
 if(a->generation!=q->actor_generation||a->costume!=q->costume_id)return r;
 r.before=r.after=*live;r.costume_before=r.costume_after=a->costume;
 r.facing_before=a->facing;r.facing_after=q->facing;r.redraw_before=r.redraw_after=a->need_redraw;
 if(a->facing==q->facing){r.status=ACB_UNCHANGED;return r;}
 if(!a->costume){a->facing=q->facing;r.status=ACB_CHANGED;return r;}
 unsigned dir=q->facing>=71&&q->facing<=109?1:q->facing>=109&&q->facing<=251?2:
              q->facing>=251&&q->facing<=289?0:3;
 ActorCostumeLive staged=*live;unsigned decode_count=0;
 for(unsigned i=0;i<16;i++) {
  uint16_t old=staged.data.frame[i];if(old==UINT16_MAX)continue;
  if((old&3)==dir&&(old>>2)==staged.frame_byte)continue;
  if(!resource||resource->kind!=FULL_RESOURCE_COSTUME||resource->id!=a->costume||
     resource->backing!=FULL_RESOURCE_BACKING_AVAILABLE||!resource->bytes){r.status=ACB_NEED_RESOURCE;return r;}
  if(!resource->resident){r.status=ACB_NEED_RESIDENCY;return r;}
  char hash[65];hex(resource->identity.sha256,hash);
  if(resource->identity.generation!=q->resource_generation||memcmp(hash,q->resource_sha256,65))return r;
  uint32_t frame=old>>2;ActorCostumeLive decode_before={0};if(capture_history)decode_before=staged;
  staged.frame_byte=(uint8_t)frame;
  ActorCostumeDecodeRequest nested=*q;nested.frame=frame;nested.usemask=0xffff;
  ActorCostumeDecodeResult decoded=actor_costume_decode(&nested,&staged.data,resource->bytes,resource->size,verify);
  if(decoded.status==ACD_CAPACITY){r.status=ACB_CAPACITY;return r;}
  if(decoded.status!=ACD_OK&&decoded.status!=ACD_NO_ANIMATION){r.status=ACB_BAD_RESOURCE;return r;}
  staged.data=decoded.after;r.channel_mask|=decoded.channel_mask;
  if(capture_history)r.trace[decode_count]=(ActorCostumeDecodeTrace){.frame=frame,.channel_mask=decoded.channel_mask,
                                                                    .before=decode_before,.after=staged};
  decode_count++;
 }
 *live=staged;a->facing=q->facing;a->need_redraw=true;
 r.after=staged;r.redraw_after=true;r.resource_used=decode_count!=0;
 r.trace_count=capture_history?decode_count:0;r.ordered_history_unavailable=capture_history&&decode_count>1;
 r.status=ACB_CHANGED;return r;
}
