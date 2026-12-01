/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "actor_visible_pipeline.h"
#include <string.h>
#include <stdlib.h>
ActorVisiblePipelineResult actor_visible_pipeline(const ActorLogicState *state,const ActorCostumeContext *costumes,
 const ActorCostumePresentation *presentation,size_t n,const ActorGeometryContext *geometry,
 const ActorLogicSource *source,unsigned version,unsigned id,int32_t new_costume,uint64_t epoch,
 uint64_t generation,uint16_t walk_script,bool enhancements_disabled,bool capture,ActorShowScale scale,
 const uint16_t *palette,size_t palette_values,const FullResourceEntry *room,ActorGeometryVerifyRoom room_verify,
 void *room_opaque,const int32_t *vars,size_t var_count,ActorGeometryGame game,const FullResourceEntry *costume,
 ActorCostumeHashVerifier costume_verify,const ActorShowFrames *frames) {
 ActorVisiblePipelineResult r={.status=AVP_INVALID};
 if(!state||!costumes||!presentation||!palette||!state->actors||!costumes->current||
    !state->room_context_known||!state->current_room||id>=state->actor_count||state->actor_count>256||
    n!=state->actor_count||costumes->count!=n||palette_values!=n*256||!state->actors[id].visible)return r;
 ActorLogicActor *actors=malloc(n*sizeof *actors);ActorCostumeLive *lives=malloc(n*sizeof *lives);
 ActorCostumePresentation *pres=malloc(n*sizeof *pres);uint16_t *colors=malloc(palette_values*sizeof *colors);
 if(!actors||!lives||!pres||!colors){r.status=AVP_CAPACITY;goto done;}
 memcpy(actors,state->actors,n*sizeof *actors);memcpy(lives,costumes->current,n*sizeof *lives);
 memcpy(pres,presentation,n*sizeof *pres);memcpy(colors,palette,palette_values*sizeof *colors);
 ActorLogicState s=*state;s.actors=actors;ActorCostumeContext c=*costumes;c.current=lives;
 uint8_t room_id=s.current_room;s.current_room=0;
 r.hide_assign=actor_costume_visible_zero(&s,&c,pres,n,version,id,new_costume,epoch,generation,colors,palette_values,capture);
 s.current_room=room_id;
 if(r.hide_assign.status==ACV_NEED_MOVEMENT){r.status=AVP_NEED_MOVEMENT;goto done;}
 if(r.hide_assign.status!=ACV_CHANGED)goto done;
 r.show=actor_show_stage(&s,&c,geometry,source,version,id,epoch,generation,walk_script,enhancements_disabled,capture,
  scale,room,room_verify,room_opaque,vars,var_count,game,costume,costume_verify,frames);
 if(r.show.status!=SHOW_OK){r.status=AVP_SHOW_BLOCKED;goto done;}
 r.status=AVP_OK;r.history_captured=capture;r.presentation=pres[id];memcpy(r.palette,colors+(size_t)id*256,sizeof r.palette);
done:free(actors);free(lives);free(pres);free(colors);return r;
}
