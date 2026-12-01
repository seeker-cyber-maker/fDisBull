/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/full_runtime.h"
#include <assert.h>
#include <string.h>

int main(void)
{
 int32_t vars[64]={0};ScummFullState full={.vars=vars,.variable_count=64,.cutscene_exit_key=-1,.service_epoch=3,.view_id=1};
 ScummState cpu={0};ScummFullCapture capture;
 const uint8_t code[]={0x96,40,20,0};vars[20]=-1;
 assert(!scumm_full_execute(2,0,code,sizeof(code),&cpu,&full,&capture));
 assert(cpu.status==S_PENDING && cpu.pc==0 && cpu.retired==0);
 assert(full.pending.id==1 && full.pending.epoch==3 && full.pending.upper_bound==UINT32_MAX);
 assert(capture.service_phase==1 && capture.resolved[1]==-1);
 assert(!scumm_full_execute(2,0,code,sizeof(code),&cpu,&full,&capture));
 assert(cpu.status==S_PENDING && full.pending.id==1 && capture.service_phase==0);
 full.pending.reply_queued=true;full.pending.reply=UINT32_MAX;
 assert(scumm_full_execute(2,0,code,sizeof(code),&cpu,&full,&capture));
 assert(cpu.pc==3 && cpu.retired==1 && vars[40]==-1 && !full.pending.active);
 assert(capture.service_phase==2 && capture.has_destination && capture.after==-1);
 assert(scumm_full_execute(2,0,code,sizeof(code),&cpu,&full,&capture));
 assert(cpu.status==S_RETURN && cpu.retired==2);
 return 0;
}
