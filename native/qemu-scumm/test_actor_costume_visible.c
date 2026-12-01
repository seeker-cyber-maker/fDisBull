/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/actor_costume_visible.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
int main(void) {
 ActorLogicActor actors[2]={{0}},muted_actors[2];actors[1].generation=9;actors[1].visible=true;
 actors[1].need_redraw=true;actors[1].costume=7;
 ActorLogicState state={.actors=actors,.actor_count=2,.reset_epoch=3,.room_context_known=true,.current_room=0};
 ActorCostumeLive live[2]={{0}},muted_live[2];live[1].data.anim_counter=4;live[1].data.sound_counter=5;
 live[1].data.sound_pos=6;live[1].data.stopped=7;live[1].anim_progress=8;live[1].frame_byte=9;
 ActorCostumeContext context={.count=2,.current=live,.old_bundle_no_new_costumes=true};
 ActorCostumePresentation present[2]={{0}},muted_present[2];uint16_t palette[512],muted_palette[512];
 for(unsigned i=0;i<512;i++)palette[i]=3;
 memcpy(muted_actors,actors,sizeof actors);memcpy(muted_live,live,sizeof live);memcpy(muted_present,present,sizeof present);
 memcpy(muted_palette,palette,sizeof palette);ActorLogicState quiet=state;quiet.actors=muted_actors;
 ActorCostumeContext quiet_context=context;quiet_context.current=muted_live;
 state.current_room=1;ActorCostumeLive before=live[1];
 assert(actor_costume_visible_zero(&state,&context,present,2,2,1,256,3,9,palette,512,true).status==ACV_NEED_ROOM);
 assert(!memcmp(&before,&live[1],sizeof before)&&actors[1].visible);state.current_room=0;
 actors[1].moving=1;assert(actor_costume_visible_zero(&state,&context,present,2,2,1,256,3,9,palette,512,true).status==ACV_NEED_MOVEMENT);
 assert(!memcmp(&before,&live[1],sizeof before)&&actors[1].visible);actors[1].moving=0;
 ActorCostumeVisibleResult r=actor_costume_visible_zero(&state,&context,present,2,2,1,256,3,9,palette,512,true);
 assert(r.status==ACV_CHANGED&&!actors[1].visible&&!actors[1].need_redraw&&actors[1].costume==256&&present[1].need_bg_reset);
 assert(live[1].data.needs_init&&!live[1].data.anim_counter&&!live[1].data.sound_counter&&!live[1].data.sound_pos&&
        !live[1].data.stopped&&live[1].anim_progress==8&&live[1].frame_byte==9&&palette[256+15]==15);
 const unsigned first[]={26,7,28,29,15,38,27,30};
 for(unsigned i=0;i<sizeof first/sizeof first[0];i++)assert(r.delta[i].field==first[i]);
 ActorCostumeVisibleResult silent=actor_costume_visible_zero(&quiet,&quiet_context,muted_present,2,2,1,256,3,9,muted_palette,512,false);
 assert(silent.status==ACV_CHANGED&&!silent.delta_count&&!memcmp(&muted_actors[1],&actors[1],sizeof actors[1])&&
        !memcmp(&muted_live[1],&live[1],sizeof live[1])&&!memcmp(muted_palette,palette,sizeof palette));
 uint8_t bytes[6];assert(actor_costume_presentation_snapshot_encode(present,2,bytes,sizeof bytes)&&bytes[5]==1);
 puts("visible costume tests passed");
}
