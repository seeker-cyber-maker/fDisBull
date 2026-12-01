/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/object_intrinsic_callsite.h"
#include <assert.h>
#include <string.h>
int main(void)
{
 char hash[65];memset(hash,'a',64);hash[64]=0;
 ActorLogicActor actors[2]={0};ObjectContextRuntime object={0};object.epoch=3;object.old_bundle=1;memcpy(object.catalog_sha256,hash,65);
 int32_t vars[64]={0};vars[40]=1;ScummFullState full={.vars=vars,.variable_count=64,.view_id=1,.active_slot=2,.active_generation=9,.actor_enabled=true,.object_context=&object};
 full.actor.state=(ActorLogicState){.actors=actors,.actor_count=2,.room_context_known=true,.current_room=2,.room_generation=7};memcpy(full.active_code_sha256,hash,65);
 ScummState cpu={0};const uint8_t code[]={0x87,40};ScummInsn insn;assert(scumm_full_decode(2,0,code,sizeof code,0,&full,&insn));
 ObjectVisualIntrinsicRequest request={.operation=OBJECT_VISUAL_INTRINSIC_ON,.object_id=1,.current_room_known=1,.current_room=2,.actor_room_generation=7};
 ObjectContextCallsite c={.version=2,.dialect=0,.old_bundle=1,.operation=OI_SET_INTRINSIC_ON,.resolved_id=1,.view_id=1,.pc=0,.next_pc=insn.next,.slot=2,.slot_generation=9,.object_epoch=3};memcpy(c.code_sha256,hash,65);memcpy(c.catalog_sha256,hash,65);
 ObjectIntrinsicCpuCallsite live={.full=&full,.cpu=&cpu,.request=&request,.code=code,.size=sizeof code,.version=2,.dialect=0};
 assert(object_intrinsic_cpu_validate(&c,OBJECT_VISUAL_INTRINSIC_ON,&live));
 cpu.pc=1;assert(!object_intrinsic_cpu_validate(&c,OBJECT_VISUAL_INTRINSIC_ON,&live));cpu.pc=0;
 full.actor.state.current_room=3;assert(!object_intrinsic_cpu_validate(&c,OBJECT_VISUAL_INTRINSIC_ON,&live));full.actor.state.current_room=2;
 full.actor.state.room_generation++;assert(!object_intrinsic_cpu_validate(&c,OBJECT_VISUAL_INTRINSIC_ON,&live));full.actor.state.room_generation--;
 full.active_generation++;assert(!object_intrinsic_cpu_validate(&c,OBJECT_VISUAL_INTRINSIC_ON,&live));full.active_generation--;
 vars[40]=2;assert(!object_intrinsic_cpu_validate(&c,OBJECT_VISUAL_INTRINSIC_ON,&live));vars[40]=1;
 assert(!object_intrinsic_cpu_validate(&c,OBJECT_VISUAL_INTRINSIC_OFF,&live));return 0;
}
