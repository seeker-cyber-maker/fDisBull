/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/actor_elevation_callsite.h"
#include <assert.h>
#include <string.h>
int main(void)
{
 char hash[65];memset(hash,'a',64);hash[64]=0;
 ActorLogicActor actors[2]={0};ActorLogicState state={.actors=actors,.actor_count=2,.reset_epoch=1};
 int32_t heights[2]={0,400},vars[64]={0};vars[50]=65537;
 ActorElevationContext context;assert(actor_elevation_init(&context,&state,2,0,hash,heights,2,1));
 ScummFullState full={.vars=vars,.variable_count=64,.view_id=1,.active_slot=2,.active_generation=9,.elevation_context=&context};
 memcpy(full.active_code_sha256,hash,65);ScummState cpu={0};const uint8_t code[]={0x7d,1,50};
 ActorElevationRequest q={.code=code,.code_size=sizeof code,.epoch=1,.actor_epoch=1,.actor_id=1,.operand=65537,.set=1};
 q.source.kind=3;q.source.source_id=1;q.source.slot=2;q.source.slot_generation=9;memcpy(q.source.code_sha256,hash,65);memcpy(q.source.catalog_sha256,hash,65);
 assert(scumm_full_decode(2,0,code,sizeof code,0,&full,&q.insn));
 ActorElevationCpuCallsite live={.full=&full,.cpu=&cpu,.code=code,.size=sizeof code,.version=2,.dialect=0};
 ActorElevationPlan plan;assert(actor_elevation_plan(&context,&q,actor_elevation_cpu_validate,&live,&plan)==AE_READY);
 live.version=1;assert(actor_elevation_commit(&context,&q,actor_elevation_cpu_validate,&live,&plan)==AE_STALE);live.version=2;
 live.dialect=1;assert(actor_elevation_commit(&context,&q,actor_elevation_cpu_validate,&live,&plan)==AE_STALE);live.dialect=0;
 cpu.pc=1;assert(actor_elevation_commit(&context,&q,actor_elevation_cpu_validate,&live,&plan)==AE_STALE);cpu.pc=0;
 full.active_generation++;assert(actor_elevation_commit(&context,&q,actor_elevation_cpu_validate,&live,&plan)==AE_STALE);full.active_generation--;
 vars[50]=-1;assert(actor_elevation_commit(&context,&q,actor_elevation_cpu_validate,&live,&plan)==AE_STALE);vars[50]=65537;
 assert(context.current[1]==400&&!actors[1].need_redraw);assert(actor_elevation_commit(&context,&q,actor_elevation_cpu_validate,&live,&plan)==AE_READY);
 assert(context.current[1]==1&&actors[1].need_redraw);return 0;
}
