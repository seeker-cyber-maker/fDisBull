/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "actor_visible_moving.h"
#include <string.h>
#include <stdlib.h>
static void hashhex(const uint8_t *b,char h[65]){static const char x[]="0123456789abcdef";for(unsigned i=0;i<32;i++){h[2*i]=x[b[i]>>4];h[2*i+1]=x[b[i]&15];}h[64]=0;}
ActorVisibleMovingResult actor_visible_moving(const ActorLogicState *state,const ActorCostumeContext *costumes,
 const ActorCostumePresentation *presentation,size_t n,const ActorGeometryContext *geometry,const ActorLogicSource *source,
 unsigned version,unsigned id,int32_t value,uint64_t epoch,uint64_t generation,uint16_t walk_script,bool enhancements_disabled,
 bool capture,ActorShowScale scale,const uint16_t *palette,size_t palette_values,const FullResourceEntry *room,
 ActorGeometryVerifyRoom room_verify,void *room_opaque,const int32_t *vars,size_t var_count,ActorGeometryGame game,
 const FullResourceEntry *old_resource,ActorCostumeHashVerifier old_verify,const FullResourceEntry *new_resource,
 ActorCostumeHashVerifier new_verify,const ActorShowFrames *frames){
 ActorVisibleMovingResult r={.status=AVM_INVALID};
 if(!state||!costumes||!state->actors||!costumes->current||!source||!frames||id>=state->actor_count||
    state->actor_count>256||costumes->count!=state->actor_count||!state->actors[id].visible||!state->actors[id].moving||
    state->reset_epoch!=epoch||state->actors[id].generation!=generation||version<1||version>2||!enhancements_disabled)return r;
 if(walk_script){r.status=AVM_NEED_WALK_SCRIPT;return r;}
 ActorLogicActor *actors=malloc(state->actor_count*sizeof *actors);ActorCostumeLive *live=malloc(costumes->count*sizeof *live);
 ActorCostumePresentation *pres=NULL;uint16_t *colors=NULL;
 if(!actors||!live){r.status=AVM_CAPACITY;goto done;}
 memcpy(actors,state->actors,state->actor_count*sizeof *actors);
 memcpy(live,costumes->current,costumes->count*sizeof *live);ActorLogicState s=*state;s.actors=actors;
 ActorCostumeContext c=*costumes;c.current=live;if(capture)r.needs_init_before=live[id].data.needs_init;live[id].data.needs_init=true;if(capture)r.before_stop=actors[id];actors[id].moving=0;if(capture)r.after_stop=actors[id];
 uint8_t f=frames->stand;if(f>=56&&f<=60){const uint8_t map[]={frames->init,frames->walk,frames->stand,frames->talk_start,frames->talk_stop};f=map[f-56];}
 if(f==62){r.status=AVM_BAD_FRAME;goto done;}
 ActorCostumeDecodeRequest q={.source=*source,.reset_epoch=epoch,.actor_generation=generation,.actor_id=id,.costume_id=actors[id].costume,
  .facing=actors[id].facing,.usemask=0xffff,.version=version,.frame=f,.old_bundle_no_new_costumes=true};
 if(old_resource){q.resource_generation=old_resource->identity.generation;hashhex(old_resource->identity.sha256,q.resource_sha256);}
 r.old_animation=actor_costume_start(&s,&c,&q,old_resource,old_verify,capture,true);
 if(r.old_animation.status!=ACB_CHANGED&&r.old_animation.status!=ACB_UNCHANGED){r.status=AVM_OLD_ASSET_PENDING;goto done;}
 if(s.room_context_known&&s.current_room==0){
  if(!presentation||!palette||n!=s.actor_count||palette_values!=n*256)goto done;
  pres=malloc(n*sizeof *pres);colors=malloc(palette_values*sizeof *colors);if(!pres||!colors){r.status=AVM_CAPACITY;goto done;}
  memcpy(pres,presentation,n*sizeof *pres);memcpy(colors,palette,palette_values*sizeof *colors);
  r.zero_change=actor_costume_visible_zero(&s,&c,pres,n,version,id,value,epoch,generation,colors,palette_values,capture);
  if(r.zero_change.status!=ACV_CHANGED){r.status=AVM_NEW_STAGE_PENDING;goto done;}
  r.room_zero=true;r.history_captured=capture;r.zero_actor=actors[id];r.zero_costume=live[id];r.zero_presentation=pres[id];memcpy(r.zero_palette,colors+(size_t)id*256,sizeof r.zero_palette);r.status=AVM_OK;goto done;
 }
 r.rest=actor_visible_pipeline(&s,&c,presentation,n,geometry,source,version,id,value,epoch,generation,0,enhancements_disabled,capture,
  scale,palette,palette_values,room,room_verify,room_opaque,vars,var_count,game,new_resource,new_verify,frames);
 if(r.rest.status!=AVP_OK){r.status=AVM_NEW_STAGE_PENDING;goto done;}r.status=AVM_OK;r.history_captured=capture;
done:free(actors);free(live);free(pres);free(colors);return r;
}
