/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/actor_costume.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
int main(void) {
    ActorLogicActor actors[2]={{0}};ActorLogicState s={.actors=actors,.actor_count=2};
    ActorCostumeData data[2]={{0}},saved[2];uint16_t palette[512],old[512];
    for(unsigned i=0;i<512;i++)palette[i]=333;
    data[1].anim_counter=7;data[1].current[3]=5;data[1].needs_init=false;
    memcpy(saved,data,sizeof data);memcpy(old,palette,sizeof palette);
    actors[1].visible=true;
    assert(actor_costume_set(&s,2,0,false,1,65535,data,2,palette,512).status==AC_BAD_ARGUMENT);
    assert(actor_costume_set(&s,2,0,true,1,65535,data,2,palette,512).status==AC_NEED_VISIBLE_ASSETS);
    assert(!memcmp(saved,data,sizeof data)&&!memcmp(old,palette,sizeof palette)&&actors[1].costume==0);
    actors[1].visible=false;
    assert(actor_costume_set(&s,2,0,true,1,65535,data,2,palette,511).status==AC_NEED_PALETTE);
    assert(!memcmp(saved,data,sizeof data)&&!memcmp(old,palette,sizeof palette));
    ActorCostumeResult r=actor_costume_set(&s,2,0,true,1,65535,data,2,palette,512);
    assert(r.status==AC_CHANGED && r.after==65535 && r.reset_palette_count==16 && actors[1].costume==65535);
    assert(data[1].needs_init && data[1].anim_counter==0 && data[1].current[3]==65535);
    for(unsigned i=0;i<16;i++)assert(palette[256+i]==i && data[1].frame[i]==65535);
    assert(palette[272]==333 && !actors[1].need_redraw);
    memcpy(old,palette,sizeof palette);
    assert(actor_costume_set(&s,1,0,true,1,256,data,2,NULL,0).status==AC_CHANGED);
    assert(actors[1].costume==256 && !memcmp(old,palette,sizeof palette));
    uint8_t snapshot[306];assert(actor_costume_snapshot_size(2)==sizeof snapshot);
    assert(actor_costume_snapshot_encode(data,2,snapshot,sizeof snapshot));
    assert(snapshot[0]==2 && snapshot[155]==1);
    puts("actor costume tests passed");
}
