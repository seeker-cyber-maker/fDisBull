/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/verb_complement.h"
#include <assert.h>
#include <string.h>
typedef struct TestBinding {const uint8_t *code;size_t size;const ScummRuntime *runtime;uint8_t version;} TestBinding;
static bool verify(const VerbComplementRequest *q,void *opaque){TestBinding *b=opaque;ScummInsn actual;if(q->code!=b->code||q->code_size!=b->size||q->profile.version!=b->version||q->view_id!=1||q->slot!=0||q->slot_generation!=3||!scumm_decode_profile(b->version,0,b->code,b->size,0,&actual))return false;return actual.pc==q->insn.pc&&actual.opcode==q->insn.opcode&&actual.size==q->insn.size&&actual.subop==q->insn.subop&&actual.handler_id==q->insn.handler_id;}
static VerbComplementRequest request(const uint8_t *code,size_t n,uint8_t version,const char *hash){VerbComplementRequest q={.profile={.version=version,.game_version=version,.dialect=0,.name_translation_known=1},.code=code,.code_size=n,.view_id=1,.slot_generation=3,.epoch=1};memcpy(q.catalog_sha256,hash,65);memcpy(q.code_sha256,hash,65);assert(scumm_decode_profile(version,0,code,n,0,&q.insn));q.resolved_count=q.insn.count;for(size_t i=0;i<q.resolved_count;i++)q.resolved[i]=q.insn.arg[i].value;return q;}
int main(void){
 char hash[65];memset(hash,'a',64);hash[64]=0;uint8_t name[]={'A',0};ScummViewResource resource={.bytes=name,.size=2,.version=2};memset(resource.sha256,'a',64);ScummCodeView view={.resource=&resource,.body_size=2};memset(view.body_sha256,'a',64);ScummCodeView store[2];ScummViewRegistry registry={.views=store,.capacity=2};uint32_t id;assert(scumm_view_intern(&registry,&view,&id)&&id==1);
 ScummRuntime runtime={.enabled=1};ScummVerbProvenance provenance={0};VerbComplementSlot slots[SCUMM_VERBS]={0};for(unsigned i=0;i<SCUMM_VERBS;i++)slots[i].old_left=-1;slots[1].old_top=-10;VerbComplement ctx;assert(verb_complement_init(&ctx,&runtime,&provenance,&registry,2,hash,slots,0,1));
 const uint8_t mode[]={0x7a,0xff,44,1};TestBinding binding={mode,sizeof mode,&runtime,2};VerbComplementRequest q=request(mode,sizeof mode,2,hash);VerbComplementPlan p;assert(verb_complement_plan(&ctx,&q,verify,&binding,&p)==VC_READY&&p.verb.slot==0&&p.draw_calls==1&&p.hover_calls==1);assert(verb_complement_commit(&ctx,&q,verify,&binding,&p)==VC_READY&&runtime.verbs[0].mode==1&&ctx.generation==1);
 q.generation=1;runtime.user_state=0x80;assert(verb_complement_plan(&ctx,&q,verify,&binding,&p)==VC_NEEDS_HOVER);runtime.user_state=0;
 runtime.verbs[1].id=44;runtime.verbs[1].mode=0;assert(verb_complement_plan(&ctx,&q,verify,&binding,&p)==VC_NEEDS_DRAW);runtime.verbs[1].id=0;
 const uint8_t del[]={0x7a,0,0};binding.code=del;binding.size=sizeof del;q=request(del,sizeof del,2,hash);q.generation=1;runtime.verbs[1].id=44;runtime.verbs[1].mode=1;runtime.verbs[1].name_pc=0;runtime.verbs[1].name_size=1;provenance.names[1].valid=1;provenance.names[1].view_id=1;memcpy(provenance.names[1].code_sha256,hash,65);
 assert(verb_complement_plan(&ctx,&q,verify,&binding,&p)==VC_READY&&p.draw_calls==2&&p.hover_calls==2);VerbComplementPlan keep=p;ctx.current[1].old_left=0;assert(verb_complement_commit(&ctx,&q,verify,&binding,&keep)==VC_NEEDS_DRAW&&runtime.verbs[1].id==44);ctx.current[1].old_left=-1;
 assert(verb_complement_commit(&ctx,&q,verify,&binding,&keep)==VC_READY&&runtime.verbs[1].id==0&&runtime.verbs[1].mode==0&&!provenance.names[1].valid&&ctx.current[1].old_top==-10);
 uint8_t snap[VERB_COMPLEMENT_SNAPSHOT_SIZE];assert(verb_complement_snapshot(&ctx,snap,sizeof snap));assert(!verb_complement_snapshot(&ctx,snap,sizeof snap-1));assert(verb_complement_reset(&ctx,2)&&ctx.current[1].old_top==-10&&ctx.generation==3);assert(!verb_complement_reset(&ctx,2));
 ScummRuntime full_runtime={0};ScummVerbProvenance full_provenance={0};VerbComplement full_ctx;
 assert(!verb_complement_init(&full_ctx,&full_runtime,&full_provenance,&registry,2,hash,slots,0,1));
 assert(verb_complement_init_full(&full_ctx,&full_runtime,&full_provenance,&registry,2,hash,slots,0,1));
 binding=(TestBinding){mode,sizeof mode,&full_runtime,2};q=request(mode,sizeof mode,2,hash);
 assert(verb_complement_plan(&full_ctx,&q,verify,&binding,&p)==VC_READY);
 assert(verb_complement_commit(&full_ctx,&q,verify,&binding,&p)==VC_READY && full_runtime.verbs[0].mode==1 && !full_runtime.enabled);
 return 0;
}
