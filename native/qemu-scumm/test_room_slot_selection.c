/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "overlay/target/scumm/cpu.h"
#include <assert.h>
int main(void){
 ScummCPU *cpu=g_new0(ScummCPU,1);ScummScheduler sched={.slot_capacity=3};cpu->scheduler=&sched;cpu->env.full_mode=true;cpu->active_slot=1;cpu->env.view_id=77;cpu->env.state.pc=9;cpu->env.state.status=S_READY;
 uint8_t bytes[]={0,0};GChecksum *sum=g_checksum_new(G_CHECKSUM_SHA256);g_checksum_update(sum,bytes,sizeof bytes);FullResourceEntry entry={.kind=FULL_RESOURCE_ROOM,.id=45,.backing=FULL_RESOURCE_BACKING_AVAILABLE,.resident=1,.bytes=bytes,.size=2};gsize length=32;g_checksum_get_digest(sum,entry.identity.sha256,&length);entry.identity.view_id=99;entry.identity.generation=1;
 ScummViewResource res={.bytes=bytes,.size=2,.id=45,.kind=FULL_RESOURCE_SCUMM_ROOM,.version=2,.guest_base=65536};memcpy(res.sha256,g_checksum_get_string(sum),65);g_checksum_free(sum);
 ScummCodeView views[1],view={.resource=&res,.body_size=2,.entry_id=ROOM_EXEC_ENTRY,.source_kind=2};memcpy(view.body_sha256,res.sha256,65);cpu->full_registry=(ScummViewRegistry){.views=views,.capacity=1};uint32_t id;assert(scumm_view_intern(&cpu->full_registry,&view,&id));
 cpu->full.resource_runtime=(FullResourceRuntime){.initialized=true,.version=2,.reset_epoch=4};cpu->full.resource_runtime.catalog.entries=&entry;cpu->full.resource_runtime.catalog.entry_count=1;cpu->full.resource_runtime.catalog.reset_epoch=4;
 sched.slots[2]=(ScummSchedSlot){.status=SCUMM_SLOT_RUNNABLE,.scope=SCUMM_SCOPE_ROOM,.script_id=ROOM_EXEC_ENTRY,.room_id=45,.starts=3,.pc=0};
 assert(!scumm_multi_pass(cpu)&&cpu->env.state.status==S_BLOCKED&&cpu->active_slot==1&&cpu->env.view_id==77&&cpu->env.state.pc==9&&sched.cycle==0);
 cpu->env.state.status=S_READY;cpu->full.room_exec_blocked=0;assert(room_slot_view_bind(cpu->full_room_slots,SCUMM_SCHED_MAX_SLOTS,&sched,&cpu->full_registry,&cpu->full.resource_runtime,2,id,0));
 assert(scumm_multi_pass(cpu)&&cpu->active_slot==2&&cpu->env.view_id==id&&cpu->env.state.pc==0&&sched.cycle==1);
 g_free(cpu);return 0;
}
