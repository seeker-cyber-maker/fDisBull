/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/room_color_callsite.h"
#include <assert.h>
#include <string.h>
int main(void){
 char h[65];memset(h,'a',64);h[64]=0;ActorLogicActor rows[2]={0};int32_t vars[64]={0};vars[50]=10;vars[51]=11;
 ScummFullState f={.vars=vars,.variable_count=64,.view_id=1,.active_slot=2,.active_generation=9,.actor_enabled=true};f.actor.state=(ActorLogicState){.actors=rows,.actor_count=2,.room_context_known=true,.current_room=2,.reset_epoch=1,.room_generation=3};memcpy(f.active_code_sha256,h,65);
 RoomOwnedState initial={0};RoomOwnedContext c;assert(room_owned_init(&c,2,ROOM_PROFILE_CLASSIC_DOS_SMALL_HEADER_NON_HE_MANIAC_ZAK,h,&f.actor.state,&initial,1));
 const uint8_t code[]={0xf3,50,51,0xe2};ScummState cpu={0};RoomColorCpuCallsite live={.full=&f,.cpu=&cpu,.room=&c,.code=code,.size=sizeof code,.version=2,.dialect=ACTOR_LOGIC_CLASSIC};
 RoomColorRequest q={.a=10,.b=11,.selector=0xe2};q.source=(RoomOwnedRequest){.epoch=1,.actor_epoch=1,.room_generation=3,.source_view_id=1,.slot=2,.slot_generation=9,.expected_room=2};memcpy(q.source.catalog_sha256,h,65);memcpy(q.source.code_sha256,h,65);
 RoomColorPlan plan;assert(room_color_plan(&c,&q,room_color_cpu_validate,&live,&plan)==ROOM_COLOR_OK);
 cpu.pc=1;assert(room_color_commit(&c,&q,&live,&plan)==ROOM_COLOR_STALE);cpu.pc=0;
 f.active_generation++;assert(room_color_commit(&c,&q,&live,&plan)==ROOM_COLOR_STALE);f.active_generation--;
 vars[50]++;assert(room_color_commit(&c,&q,&live,&plan)==ROOM_COLOR_STALE);vars[50]--;
 f.actor.state.room_generation++;assert(room_color_commit(&c,&q,&live,&plan)==ROOM_COLOR_STALE);f.actor.state.room_generation--;
 f.actor.state.current_room++;assert(room_color_commit(&c,&q,&live,&plan)==ROOM_COLOR_STALE);f.actor.state.current_room--;
 q.selector=3;assert(room_color_commit(&c,&q,&live,&plan)==ROOM_COLOR_STALE);q.selector=0xe2;
 c.current.room_palette[12]=2;assert(room_color_commit(&c,&q,&live,&plan)==ROOM_COLOR_STALE);c.current.room_palette[12]=0;
 assert(room_color_commit(&c,&q,&live,&plan)==ROOM_COLOR_OK);assert(c.current.room_palette[11]==10&&c.current.full_redraw&&c.generation==1);
 assert(room_color_commit(&c,&q,&live,&plan)==ROOM_COLOR_STALE);
 q.source.generation=c.generation;c.generation=UINT64_MAX;q.source.generation=UINT64_MAX;assert(room_color_plan(&c,&q,room_color_cpu_validate,&live,&plan)==ROOM_COLOR_CAPACITY);
 return 0;
}
