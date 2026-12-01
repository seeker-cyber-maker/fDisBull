/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/room_continuation_callsite.h"
#include <assert.h>
#include <string.h>
int main(void){
 char hash[65];memset(hash,'a',64);hash[64]=0;int32_t vars[64]={0};vars[40]=45;
 ScummFullState f={0};ScummState cpu={.pc=0,.retired=19};f.vars=vars;f.variable_count=64;f.service_epoch=5;f.view_id=1;f.active_slot=2;f.active_generation=7;f.active_script=8;f.root_script_id=8;memcpy(f.active_code_sha256,hash,65);f.actor_enabled=true;
 ActorLogicActor actor[1]={0};f.actor.state=(ActorLogicState){.actors=actor,.actor_count=1,.room_context_known=true,.current_room=0,.reset_epoch=3,.room_generation=4};
 RoomOwnedState initial={0};RoomOwnedContext room;assert(room_owned_init(&room,2,2,hash,&f.actor.state,&initial,2));f.room_owned_context=&room;
 ScummScheduler sched={.slot_capacity=3};sched.slots[2]=(ScummSchedSlot){.status=SCUMM_SLOT_RUNNABLE,.scope=SCUMM_SCOPE_GLOBAL,.script_id=8,.starts=7,.pc=0};f.live_scheduler=&sched;
 const uint8_t code[]={0xf2,40};ScummViewResource resource={.bytes=code,.size=2,.id=8,.kind=2,.version=2};memcpy(resource.sha256,hash,65);
 ScummCodeView view={.resource=&resource,.body_size=2,.entry_id=8};memcpy(view.body_sha256,hash,65);ScummCodeView slots[1];ScummViewRegistry registry={.views=slots,.capacity=1};uint32_t id;assert(scumm_view_intern(&registry,&view,&id)&&id==1);f.live_view_registry=&registry;
 RoomContinuationCpu l={.full=&f,.cpu=&cpu,.code=code,.size=2,.version=2,.beginning=true};RoomContinuationIdentity p;memset(&p,0x5a,sizeof p);RoomContinuationIdentity sentinel=p;
 sched.slots[2].pc=1;assert(!room_continuation_capture(&l,&p)&&!memcmp(&p,&sentinel,sizeof p));sched.slots[2].pc=0;
 vars[40]=0;assert(!room_continuation_capture(&l,&p)&&!memcmp(&p,&sentinel,sizeof p));vars[40]=45;
 assert(room_continuation_capture(&l,&p)&&p.target==45&&p.parent_retired==19&&p.parent_next==2&&p.parent_scope==SCUMM_SCOPE_GLOBAL);
 RoomContinuation exhausted={.epoch=5,.next_id=UINT64_MAX},unchanged=exhausted;assert(!room_continuation_reserve(&exhausted,&p,room_continuation_cpu_verify,&l)&&!memcmp(&exhausted,&unchanged,sizeof exhausted));
 cpu.pc=1;assert(!room_continuation_cpu_verify(&p,&l));cpu.pc=0;f.actor.state.reset_epoch++;assert(!room_continuation_cpu_verify(&p,&l));f.actor.state.reset_epoch--;room.generation++;assert(!room_continuation_cpu_verify(&p,&l));room.generation--;f.active_generation++;assert(!room_continuation_cpu_verify(&p,&l));f.active_generation--;
 const uint8_t same[]={0xf2,40};l.code=same;assert(!room_continuation_cpu_verify(&p,&l));l.code=code;
 RoomContinuation c={.epoch=5};assert(room_continuation_reserve(&c,&p,room_continuation_cpu_verify,&l)&&c.active&&c.parent.id==1&&c.phase==ROOM_CONT_START);assert(!room_continuation_reserve(&c,&p,room_continuation_cpu_verify,&l));
 l.beginning=false;cpu.pc=77;cpu.retired=23;vars[40]=99;assert(room_continuation_parent_valid(&c,room_continuation_cpu_verify,&l));
 sched.slots[2].starts++;assert(!room_continuation_parent_valid(&c,room_continuation_cpu_verify,&l));sched.slots[2].starts--;
 sched.slots[2].status=SCUMM_SLOT_STOPPED;assert(!room_continuation_parent_valid(&c,room_continuation_cpu_verify,&l));sched.slots[2].status=SCUMM_SLOT_RUNNABLE;
 sched.slots[2].pc=1;assert(!room_continuation_parent_valid(&c,room_continuation_cpu_verify,&l));sched.slots[2].pc=0;
 slots[0].body_sha256[0]='b';assert(!room_continuation_parent_valid(&c,room_continuation_cpu_verify,&l));slots[0].body_sha256[0]='a';
 assert(!room_continuation_reset(&c,5)&&c.active);assert(room_continuation_reset(&c,6));assert(!c.active&&c.epoch==6&&c.next_id==1&&!room_continuation_parent_valid(&c,room_continuation_cpu_verify,&l));
 return 0;
}
