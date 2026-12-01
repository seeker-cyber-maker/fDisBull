/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/verb_complement_callsite.h"
#include "overlay/target/scumm/verb_declaration.h"
#include "overlay/target/scumm/verb_events.h"
#include <assert.h>
#include <string.h>
static bool verify_post(const VerbComplementPlan *p,void *opaque){return verb_complement_cpu_validate(&p->request,opaque);}
int main(void)
{
 uint8_t code[]={0x7a,0xff,44,0},other[]={0x7a,0xff,44,0};int32_t vars[64]={0};
 ScummViewResource resource={.bytes=code,.size=sizeof code,.version=2};memset(resource.sha256,'a',64);
 ScummCodeView view={.resource=&resource,.body_size=sizeof code};memset(view.body_sha256,'a',64);
 ScummCodeView views[1];ScummViewRegistry registry={.views=views,.capacity=1};uint32_t id;assert(scumm_view_intern(&registry,&view,&id));
 ScummRuntime runtime={0};ScummVerbProvenance provenance={0};VerbDeclaration declaration={.profile={.version=2,.game_version=2}};
 VerbAuthority authority={.runtime=&runtime,.provenance=&provenance,.views=&registry,.version=2,.epoch=1};memset(authority.catalog_sha256,'c',64);
 VerbComplement complement={.runtime=&runtime,.provenance=&provenance,.views=&registry,.version=2,.epoch=1,.full_authority=true};memset(complement.catalog_sha256,'c',64);
 ScummFullState full={.vars=vars,.variable_count=64,.view_id=id,.live_runtime=&runtime,.live_view_registry=&registry,.verb_authority=&authority,.verb_complement=&complement,.verb_provenance=&provenance,.verb_declaration=&declaration};memset(full.active_code_sha256,'a',64);
 ScummState cpu={0};VerbComplementCpuCallsite live={.full=&full,.cpu=&cpu,.code=code,.size=sizeof code,.version=2};VerbComplementRequest q={.profile=declaration.profile,.code=code,.code_size=sizeof code,.view_id=id,.epoch=1};memset(q.catalog_sha256,'c',64);memset(q.code_sha256,'a',64);
 assert(scumm_full_decode(2,0,code,sizeof code,0,&full,&q.insn));q.resolved_count=q.insn.count;for(unsigned i=0;i<q.insn.count;i++)assert(scumm_full_resolve(2,&full,&q.insn.arg[i],&q.resolved[i]));
 assert(verb_complement_cpu_validate(&q,&live));q.resolved[1]++;assert(!verb_complement_cpu_validate(&q,&live));q.resolved[1]--;
 q.slot_generation++;assert(!verb_complement_cpu_validate(&q,&live));q.slot_generation--;
 cpu.pc=1;assert(!verb_complement_cpu_validate(&q,&live));cpu.pc=0;
 live.postcommit=true;live.before_retired=4;cpu.retired=5;cpu.pc=q.insn.next;assert(verb_complement_cpu_validate(&q,&live));
 cpu.retired=6;assert(!verb_complement_cpu_validate(&q,&live));cpu.retired=5;cpu.pc=1;assert(!verb_complement_cpu_validate(&q,&live));
 live.postcommit=false;cpu.retired=0;cpu.pc=0;
 live.code=other;assert(!verb_complement_cpu_validate(&q,&live));live.code=code;
 q.insn.opcode^=1;assert(!verb_complement_cpu_validate(&q,&live));q.insn.opcode^=1;
 full.live_runtime=NULL;assert(!verb_complement_cpu_validate(&q,&live));full.live_runtime=&runtime;
 authority.views=NULL;assert(!verb_complement_cpu_validate(&q,&live));authority.views=&registry;
 complement.full_authority=false;assert(!verb_complement_cpu_validate(&q,&live));complement.full_authority=true;
 resource.version=1;assert(!verb_complement_cpu_validate(&q,&live));resource.version=2;
 /* Actual postcommit CPU is advanced; no fabricated precommit CPU is used. */
 code[3]=1;assert(scumm_full_decode(2,0,code,sizeof code,0,&full,&q.insn));q.resolved_count=q.insn.count;for(unsigned i=0;i<q.insn.count;i++)assert(scumm_full_resolve(2,&full,&q.insn.arg[i],&q.resolved[i]));
 VerbComplementPlan plan;assert(verb_complement_plan(&complement,&q,verb_complement_cpu_validate,&live,&plan)==VC_READY);
 ScummRuntime old_runtime=runtime;ScummVerbProvenance old_provenance=provenance;VerbComplement before=complement;before.runtime=&old_runtime;before.provenance=&old_provenance;
 assert(verb_complement_commit(&complement,&q,verb_complement_cpu_validate,&live,&plan)==VC_READY);
 cpu.pc=q.insn.next;cpu.retired=1;live.postcommit=true;live.before_retired=0;
 ScummChange changes[4];ScummTxnIdentity identity={0};ScummTxnBatch batch;assert(scumm_txn_begin(&batch,SCUMM_OBS_SCENE,&identity,changes,4));
 cpu.pc=0;assert(!verb_events(&batch,&complement,&before,&plan,verify_post,&live)&&batch.total==0);cpu.pc=q.insn.next;
 assert(verb_events(&batch,&complement,&before,&plan,verify_post,&live)&&batch.total==1&&changes[0].field==SCUMM_VERB_MODE&&changes[0].after==1);
 return 0;
}
