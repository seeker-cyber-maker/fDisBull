/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/room_same_load_callsite.h"
#include "overlay/target/scumm/room_same_load_events.h"
#include <assert.h>
#include <string.h>
int main(void)
{
 char hash[65];memset(hash,'a',64);hash[64]=0;
 ActorLogicActor actor[1]={0};ScummFullState full={0};full.actor_enabled=true;
 full.actor.state=(ActorLogicState){.actors=actor,.actor_count=1,.room_context_known=true,.current_room=2,.room_generation=7,.reset_epoch=3};
 RoomOwnedState initial={0};RoomOwnedContext room;assert(room_owned_init(&room,2,ROOM_PROFILE_CLASSIC_DOS_SMALL_HEADER_NON_HE_MANIAC_ZAK,hash,&full.actor.state,&initial,1));full.room_owned_context=&room;full.view_id=1;full.active_slot=2;full.active_generation=9;memcpy(full.active_code_sha256,hash,65);
 int32_t vars[64]={0};vars[40]=2;full.vars=vars;full.variable_count=64;ScummState cpu={0};const uint8_t code[]={0xf2,40};
 ScummViewResource resource={.bytes=code,.size=sizeof code,.version=2,.dialect=0};memcpy(resource.sha256,hash,65);
 ScummCodeView view={.resource=&resource,.body_size=sizeof code};memcpy(view.body_sha256,hash,65);
 ScummCodeView slots[1];ScummViewRegistry registry={.views=slots,.capacity=1};uint32_t view_id=0;assert(scumm_view_intern(&registry,&view,&view_id)&&view_id==1);full.live_view_registry=&registry;
 RoomSameLoadRequest q={.resolved_target=2,.version=2,.dialect=0,.profile=room.profile};q.source=(RoomOwnedRequest){.epoch=1,.generation=0,.actor_epoch=3,.room_generation=7,.source_view_id=1,.pc=0,.slot=2,.slot_generation=9,.expected_room=2};memcpy(q.source.code_sha256,hash,65);memcpy(q.source.catalog_sha256,hash,65);
 RoomSameLoadCpuCallsite live={.full=&full,.cpu=&cpu,.code=code,.size=sizeof code,.version=2,.dialect=0};RoomSameLoadPlan plan;
 assert(room_same_load_stage(&q,&full.actor.state,&room,room_same_load_cpu_validate,&live,&plan)==ROOM_SAME_LOAD_READY);
 ScummChange changes[2];ScummTxnBatch batch={.mask=SCUMM_OBS_SCENE,.changes=changes,.capacity=2};assert(!room_same_load_events(&batch,&room,&plan)&&batch.total==0);
 uint8_t same_bytes[]={0xf2,40};live.code=same_bytes;assert(room_same_load_commit(&plan,&q,&full.actor.state,&room,room_same_load_cpu_validate,&live,0)==ROOM_SAME_LOAD_STALE);live.code=code;
 resource.version=1;assert(room_same_load_commit(&plan,&q,&full.actor.state,&room,room_same_load_cpu_validate,&live,0)==ROOM_SAME_LOAD_STALE);resource.version=2;
 slots[0].body_sha256[0]='b';assert(room_same_load_commit(&plan,&q,&full.actor.state,&room,room_same_load_cpu_validate,&live,0)==ROOM_SAME_LOAD_STALE);slots[0].body_sha256[0]='a';
 cpu.pc=1;assert(room_same_load_commit(&plan,&q,&full.actor.state,&room,room_same_load_cpu_validate,&live,0)==ROOM_SAME_LOAD_STALE);cpu.pc=0;
 full.view_id++;assert(room_same_load_commit(&plan,&q,&full.actor.state,&room,room_same_load_cpu_validate,&live,0)==ROOM_SAME_LOAD_STALE);full.view_id--;
 full.active_generation++;assert(room_same_load_commit(&plan,&q,&full.actor.state,&room,room_same_load_cpu_validate,&live,0)==ROOM_SAME_LOAD_STALE);full.active_generation--;
 full.active_code_sha256[0]='b';assert(room_same_load_commit(&plan,&q,&full.actor.state,&room,room_same_load_cpu_validate,&live,0)==ROOM_SAME_LOAD_STALE);full.active_code_sha256[0]='a';
 vars[40]=3;assert(room_same_load_commit(&plan,&q,&full.actor.state,&room,room_same_load_cpu_validate,&live,0)==ROOM_SAME_LOAD_STALE);vars[40]=2;
 full.actor.state.reset_epoch++;assert(room_same_load_commit(&plan,&q,&full.actor.state,&room,room_same_load_cpu_validate,&live,0)==ROOM_SAME_LOAD_STALE);full.actor.state.reset_epoch--;
 full.actor.state.room_generation++;assert(room_same_load_commit(&plan,&q,&full.actor.state,&room,room_same_load_cpu_validate,&live,0)==ROOM_SAME_LOAD_STALE);full.actor.state.room_generation--;
 room.epoch++;assert(room_same_load_commit(&plan,&q,&full.actor.state,&room,room_same_load_cpu_validate,&live,0)==ROOM_SAME_LOAD_STALE);room.epoch--;
 room.generation++;assert(room_same_load_commit(&plan,&q,&full.actor.state,&room,room_same_load_cpu_validate,&live,0)==ROOM_SAME_LOAD_STALE);room.generation--;
 room.current.room_palette[3]=1;assert(room_same_load_commit(&plan,&q,&full.actor.state,&room,room_same_load_cpu_validate,&live,0)==ROOM_SAME_LOAD_STALE);room.current.room_palette[3]=0;
 assert(room.current.full_redraw==0&&room.generation==0);assert(room_same_load_commit(&plan,&q,&full.actor.state,&room,room_same_load_cpu_validate,&live,0)==ROOM_SAME_LOAD_READY);
 assert(room_same_load_events(&batch,&room,&plan)&&batch.count==1&&changes[0].field==SCUMM_ROOM_FULL_REDRAW&&changes[0].before==0&&changes[0].after==1);
 room.current.room_palette[3]=1;size_t prior=batch.total;assert(!room_same_load_events(&batch,&room,&plan)&&batch.total==prior);room.current.room_palette[3]=0;
 q.source.generation=room.generation;assert(room_same_load_stage(&q,&full.actor.state,&room,room_same_load_cpu_validate,&live,&plan)==ROOM_SAME_LOAD_READY);assert(room_same_load_commit(&plan,&q,&full.actor.state,&room,room_same_load_cpu_validate,&live,0)==ROOM_SAME_LOAD_READY);prior=batch.total;assert(room_same_load_events(&batch,&room,&plan)&&batch.total==prior);return 0;
}
