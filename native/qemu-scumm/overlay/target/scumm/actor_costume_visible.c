/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "actor_costume_visible.h"
#include <string.h>
/* ScummVM 38af1883 actor.cpp:2170-2200,3639-3683; actor.h:54-87. */
static void change(ActorCostumeVisibleResult *r,bool capture,unsigned field,unsigned subject,uint32_t before,uint32_t after) {
 if(capture&&before!=after)r->delta[r->delta_count++]=(ActorCostumeVisibleDelta){field,subject,before,after};
}
ActorCostumeVisibleResult actor_costume_visible_zero(ActorLogicState *s,ActorCostumeContext *c,
 ActorCostumePresentation *presentation,size_t count,unsigned version,int32_t id,int32_t value,
 uint64_t epoch,uint64_t generation,uint16_t *palette,size_t n,bool capture) {
 ActorCostumeVisibleResult r={.status=ACV_INVALID};
 if(!s||!c||!s->actors||!c->current||!presentation||c->count!=s->actor_count||count!=c->count||
    id<0||(size_t)id>=count||version<1||version>2||!c->old_bundle_no_new_costumes||
    s->reset_epoch!=epoch||s->actors[id].generation!=generation||!palette||n!=count*256)return r;
 if(!s->room_context_known||s->current_room!=0){r.status=ACV_NEED_ROOM;return r;}
 if(!s->actors[id].visible)return r;
 if(s->actors[id].moving){r.status=ACV_NEED_MOVEMENT;return r;}
 ActorLogicActor actor=s->actors[id];ActorCostumeLive live=c->current[id];
 ActorCostumePresentation present=presentation[id];uint16_t colors[256];memcpy(colors,palette+(size_t)id*256,sizeof colors);
 unsigned a=(unsigned)id;change(&r,capture,26,a,live.data.needs_init,1);live.data.needs_init=true;
 change(&r,capture,7,a,actor.visible,0);actor.visible=false;
 change(&r,capture,28,a,live.data.sound_counter,0);live.data.sound_counter=0;
 change(&r,capture,29,a,live.data.sound_pos,0);live.data.sound_pos=0;
 change(&r,capture,15,a,actor.need_redraw,0);actor.need_redraw=false;
 change(&r,capture,38,a,present.need_bg_reset,1);present.need_bg_reset=true;
 change(&r,capture,27,a,live.data.anim_counter,0);live.data.anim_counter=0;
 change(&r,capture,30,a,live.data.stopped,0);live.data.stopped=0;
 for(unsigned i=0;i<16;i++){unsigned subject=(a<<8)|i;
  change(&r,capture,33,subject,live.data.anim_type[i],0);live.data.anim_type[i]=0;}
 for(unsigned i=0;i<16;i++){unsigned subject=(a<<8)|i;
  change(&r,capture,34,subject,live.data.current[i],65535);live.data.current[i]=65535;}
 for(unsigned i=0;i<16;i++){unsigned subject=(a<<8)|i;
  change(&r,capture,35,subject,live.data.start[i],65535);live.data.start[i]=65535;}
 for(unsigned i=0;i<16;i++){unsigned subject=(a<<8)|i;
  change(&r,capture,36,subject,live.data.end[i],65535);live.data.end[i]=65535;}
 for(unsigned i=0;i<16;i++){unsigned subject=(a<<8)|i;
  change(&r,capture,37,subject,live.data.frame[i],65535);live.data.frame[i]=65535;}
 uint16_t costume=(uint16_t)(uint32_t)value;change(&r,capture,4,a,actor.costume,costume);actor.costume=costume;
 if(version==2)for(unsigned i=0;i<16;i++){change(&r,capture,25,(a<<8)|i,colors[i],i);colors[i]=i;}
 s->actors[id]=actor;c->current[id]=live;presentation[id]=present;memcpy(palette+(size_t)id*256,colors,sizeof colors);
 r.status=ACV_CHANGED;return r;
}
size_t actor_costume_presentation_snapshot_size(size_t n){return n>UINT32_MAX||n>SIZE_MAX-4?0:4+n;}
bool actor_costume_presentation_snapshot_encode(const ActorCostumePresentation *rows,size_t n,uint8_t *out,size_t size) {
 size_t need=actor_costume_presentation_snapshot_size(n);if(!need||!out||(n&&!rows)||size<need)return false;
 for(unsigned i=0;i<4;i++)out[i]=(uint8_t)((uint32_t)n>>(8*i));
 for(size_t i=0;i<n;i++)out[4+i]=rows[i].need_bg_reset;return true;
}
