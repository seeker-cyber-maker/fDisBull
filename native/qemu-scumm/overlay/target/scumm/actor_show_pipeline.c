/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "actor_show_pipeline.h"
#include <string.h>
#include <stdlib.h>
static void hashhex(const uint8_t *b,char h[65]){static const char x[]="0123456789abcdef";for(unsigned i=0;i<32;i++){h[i*2]=x[b[i]>>4];h[i*2+1]=x[b[i]&15];}h[64]=0;}
ActorShowResult actor_show_stage(const ActorLogicState *state,const ActorCostumeContext *costumes,
 const ActorGeometryContext *geometry,const ActorLogicSource *source,unsigned version,unsigned id,
 uint64_t epoch,uint64_t generation,uint16_t walk_script,bool enhancements_disabled,bool capture,
 ActorShowScale scale,const FullResourceEntry *room,ActorGeometryVerifyRoom room_verify,void *room_opaque,
 const int32_t *vars,size_t count,ActorGeometryGame game,const FullResourceEntry *resource,
 ActorCostumeHashVerifier costume_verify,const ActorShowFrames *frames) {
 ActorShowResult r={.status=SHOW_INVALID};
 if(!state||!state->actors||!costumes||!costumes->current||id>=state->actor_count||!frames||
    state->actors[id].visible||!costumes->old_bundle_no_new_costumes)return r;
 r.adjustment=actor_show_adjust(state,costumes,geometry,source,version,id,epoch,generation,walk_script,
                                enhancements_disabled,capture,scale,room,room_verify,room_opaque,vars,count,game);
 if(r.adjustment.status==ASA_NEED_WALK_SCRIPT){r.status=SHOW_NEED_WALK_SCRIPT;return r;}
 if(r.adjustment.status==ASA_NEED_PLAYER){r.status=SHOW_NEED_GEOMETRY;return r;}
 if(r.adjustment.status!=ASA_OK)return r;
 /* ensureResourceLoaded is a distinct staged effect even if actor is off-room. */
 ActorLogicActor actor=r.adjustment.actor;ActorCostumeLive live=r.adjustment.costume;
 if(actor.costume&&(!resource||!resource->resident||!resource->bytes||!costume_verify||
    resource->kind!=FULL_RESOURCE_COSTUME||resource->id!=actor.costume||resource->backing!=FULL_RESOURCE_BACKING_AVAILABLE)){
  r.status=SHOW_NEED_RESOURCE;return r;
 }
 if(actor.costume){char h[65];hashhex(resource->identity.sha256,h);
  if(!costume_verify(resource->bytes,resource->size,h)){r.status=SHOW_BAD_RESOURCE;return r;}
  r.resource_used=true;
 }
 r.before_reset=live;live.data.anim_counter=0;live.data.sound_counter=0;live.data.sound_pos=0;live.data.stopped=0;
 memset(live.data.anim_type,0,sizeof live.data.anim_type);
 for(unsigned i=0;i<16;i++)live.data.current[i]=live.data.start[i]=live.data.end[i]=live.data.frame[i]=UINT16_MAX;
 r.after_reset=live;
 ActorLogicActor *actors=malloc(state->actor_count*sizeof *actors);ActorCostumeLive *values=malloc(costumes->count*sizeof *values);
 if(!actors||!values){free(actors);free(values);r.status=SHOW_CAPACITY;return r;}
 memcpy(actors,state->actors,state->actor_count*sizeof *actors);memcpy(values,costumes->current,costumes->count*sizeof *values);
 actors[id]=actor;values[id]=live;ActorLogicState staged=*state;staged.actors=actors;ActorCostumeContext staged_costumes=*costumes;staged_costumes.current=values;
 const uint8_t requested[3]={frames->stand,frames->init,frames->talk_stop};
 for(unsigned i=0;i<3;i++){
  uint8_t frame=requested[i];
  if(frame>=56&&frame<=60){const uint8_t redirects[5]={frames->init,frames->walk,frames->stand,frames->talk_start,frames->talk_stop};frame=redirects[frame-56];}
  if(frame==62){r.status=SHOW_BAD_FRAME;goto done;}
  ActorCostumeDecodeRequest q={.source=*source,.reset_epoch=epoch,.actor_generation=generation,.actor_id=id,
   .costume_id=actors[id].costume,.facing=actors[id].facing,.usemask=0xffff,.version=version,.frame=frame,.old_bundle_no_new_costumes=true};
  if(resource){q.resource_generation=resource->identity.generation;hashhex(resource->identity.sha256,q.resource_sha256);}
  r.animations[i]=actor_costume_start(&staged,&staged_costumes,&q,resource,costume_verify,capture,true);
  if(r.animations[i].status!=ACB_CHANGED&&r.animations[i].status!=ACB_UNCHANGED){r.status=SHOW_BAD_RESOURCE;goto done;}
 }
 if(capture)r.actor_before_final_stop=actors[id];
 actors[id].moving=0;actors[id].visible=true;actors[id].need_redraw=true;
 r.actor=actors[id];r.after=values[id];r.scale=r.adjustment.scale;r.status=SHOW_OK;
done:free(actors);free(values);return r;
}
