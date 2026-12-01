/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/v0_bitvars_callsite.h"
#include "overlay/target/scumm/v0_bitvars_events.h"
#include <assert.h>
#include <string.h>
int main(void)
{
 uint8_t code[]={0x1d,1,2,1},copy[]={0x1d,1,2,1};int32_t vars[64]={0};char hash[65];memset(hash,'a',64);hash[64]=0;
 ScummViewResource resource={.bytes=code,.size=sizeof code,.version=0};memcpy(resource.sha256,hash,65);
 ScummCodeView view={.resource=&resource,.body_size=sizeof code};memcpy(view.body_sha256,hash,65);ScummCodeView views[1];ScummViewRegistry registry={.views=views,.capacity=1};uint32_t id;assert(scumm_view_intern(&registry,&view,&id));
 uint8_t initial[V0_BITS_BYTES]={0};V0BitsContext bits;assert(v0_bits_init(&bits,initial,hash,1));
 ScummFullState full={.vars=vars,.variable_count=64,.view_id=id,.live_view_registry=&registry,.v0_bits_context=&bits};memcpy(full.active_code_sha256,hash,65);
 ScummState cpu={0};V0BitsCpuCallsite live={.full=&full,.cpu=&cpu,.code=code,.size=sizeof code};V0BitsRequest q={.code=code,.code_size=sizeof code,.epoch=1,.view_id=id};memcpy(q.code_sha256,hash,65);memcpy(q.catalog_sha256,hash,65);
 assert(scumm_full_decode(0,0,code,sizeof code,0,&full,&q.insn));q.resolved_count=q.insn.count;for(unsigned i=0;i<q.insn.count;i++)assert(scumm_full_resolve(0,&full,&q.insn.arg[i],&q.resolved[i]));
 V0BitsPlan plan;assert(v0_bits_plan(&bits,&q,v0_bits_cpu_validate,&live,&plan)==V0_BITS_OK);
 q.resolved[1]++;assert(v0_bits_ready(&bits,&plan,v0_bits_cpu_validate,&live)==V0_BITS_OK);assert(!v0_bits_cpu_validate(&q,&live));q.resolved[1]--;
 cpu.pc=1;assert(!v0_bits_cpu_validate(&q,&live));cpu.pc=0;live.code=copy;assert(!v0_bits_cpu_validate(&q,&live));live.code=code;
 q.slot_generation++;assert(!v0_bits_cpu_validate(&q,&live));q.slot_generation--;resource.version=1;assert(!v0_bits_cpu_validate(&q,&live));resource.version=0;
 assert(v0_bits_ready(&bits,&plan,v0_bits_cpu_validate,&live)==V0_BITS_OK);v0_bits_apply(&bits,&plan);assert(bits.current[1]==4&&bits.generation==1);
 live.postcommit=true;cpu.pc=q.insn.next;cpu.retired=1;assert(v0_bits_cpu_validate(&q,&live));
 ScummTxnIdentity identity={.source_kind=3,.pc=q.insn.pc,.source_id=q.view_id,.slot=q.slot,.slot_generation=q.slot_generation};memcpy(identity.code_sha256,hash,65);ScummChange changes[2];ScummTxnBatch batch;assert(scumm_txn_begin(&batch,SCUMM_OBS_SCENE,&identity,changes,2));
 cpu.retired=2;assert(!v0_bits_events(&batch,&bits,&plan,v0_bits_cpu_validate,&live)&&batch.total==0);cpu.retired=1;
 assert(v0_bits_events(&batch,&bits,&plan,v0_bits_cpu_validate,&live)&&batch.total==1&&changes[0].domain==SCUMM_CHANGE_V0_BITS&&changes[0].subject==1&&changes[0].after==4);
 cpu.retired=2;assert(!v0_bits_cpu_validate(&q,&live));
 code[0]=0x9d;code[1]=20;vars[20]=1;cpu.pc=0;cpu.retired=0;live.postcommit=false;q.generation=bits.generation;
 assert(scumm_full_decode(0,0,code,sizeof code,0,&full,&q.insn));q.resolved_count=q.insn.count;for(unsigned i=0;i<q.insn.count;i++)assert(scumm_full_resolve(0,&full,&q.insn.arg[i],&q.resolved[i]));
 assert(v0_bits_plan(&bits,&q,v0_bits_cpu_validate,&live,&plan)==V0_BITS_OK);vars[20]=2;assert(v0_bits_ready(&bits,&plan,v0_bits_cpu_validate,&live)==V0_BITS_STALE&&bits.current[2]==0);
 return 0;
}
