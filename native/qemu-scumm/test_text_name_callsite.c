/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/text_name_callsite.h"
#include <assert.h>
#include <string.h>
static bool digest(const uint8_t *bytes,size_t size,char out[65],void *opaque){(void)opaque;unsigned v=0;for(size_t i=0;i<size;i++)v=(v*33u+bytes[i])&255u;const char hex[]="0123456789abcdef";for(unsigned i=0;i<64;i+=2){out[i]=hex[v>>4];out[i+1]=hex[v&15];}out[64]=0;return true;}
int main(void){
 uint8_t code[]={0x14,1,6,20,0},child[]={'B',0};int32_t vars[64]={0};vars[20]=1;
 ScummViewResource root={.bytes=code,.size=sizeof code,.version=2},other={.bytes=child,.size=sizeof child,.kind=1,.id=8,.version=2};
 memset(root.sha256,'a',64);memset(other.sha256,'b',64);
 ScummCodeView rv={.resource=&root,.body_size=sizeof code},cv={.resource=&other,.body_size=sizeof child};
 memset(rv.body_sha256,'a',64);memset(cv.body_sha256,'b',64);ScummCodeView slots[2];ScummViewRegistry registry={.views=slots,.capacity=2};uint32_t rid,cid;
 assert(scumm_view_intern(&registry,&rv,&rid)&&scumm_view_intern(&registry,&cv,&cid));
 ActorNameEntry names[2]={0};names[1].present=true;names[1].source=(ActorNameSource){.view_id=cid,.resource_kind=1,.resource_id=8,.body_size=sizeof child};memset(names[1].source.resource_sha256,'b',64);memset(names[1].source.code_sha256,'b',64);names[1].size=sizeof child;
 ActorLogicActor actors[2]={0};actors[1].room=2;
 TextPrintContext text={.plain_conversion_profile=true,.enhancements_disabled=true,.translation_disabled=true,.screen_width=320};text.current.epoch=3;memset(text.catalog_sha256,'c',64);
 ScummFullState full={.vars=vars,.variable_count=64,.view_id=rid,.text_context=&text,.actor_enabled=true,.actor_names=names};full.actor.state.actor_count=2;full.actor.state.actors=actors;full.actor.state.room_context_known=true;full.actor.state.current_room=1;full.actor.state.reset_epoch=3;memset(full.actor.catalog_sha256,'c',64);
 assert(text_source_from_view(&rv,rid,&full.active_text_source));ScummInsn insn;assert(scumm_full_decode(2,0,code,sizeof code,0,&full,&insn));
 TextPrintRequest request={.version=2,.enhancements_disabled=true,.translation_disabled=true,.plain_conversion_profile=true,.epoch=3,.resolved_actor=1,.screen_width=320,.code=code,.code_size=sizeof code,.source=full.active_text_source,.insn=insn,.variables=vars,.variable_count=64};
 full.live_view_registry=&registry;full.live_text_digest=digest;
 uint8_t rooms[]={0,2};request.room_known=true;request.current_room=1;request.actor_count=2;request.actor_rooms=rooms;
 ScummState cpu={0};TextNameCpuContext ctx={.callsite={.full=&full,.code=code,.size=sizeof code,.pc=0,.version=2},.cpu=&cpu,.request=&request,.registry=&registry,.digest=digest};
 TextLogicRequest scan={.source=request.source,.version=2,.dialect=TEXT_CLASSIC,.format=TEXT_PARSE_STRING,.bytes=code,.size=sizeof code,.start=insn.payload_pc};TextLogicToken tokens[8];TextLogicResult parsed;assert(text_logic_scan(&scan,tokens,8,&parsed)==TEXT_LOGIC_OK);
 request.expand_name=text_cpu_expand_name;request.expand_opaque=&ctx;
 TextPrintPlan plan;assert(text_print_plan(&text.current,&request,text_cpu_validate_callsite,&ctx.callsite,&plan)==TP_READY);
 names[1].instruction_pc++;assert(text_print_commit(&text.current,&request,text_cpu_validate_callsite,&ctx.callsite,&plan)==TP_STALE);names[1].instruction_pc--;
 uint8_t out[8]={0};char authority[65]={0};size_t used=99;assert(text_cpu_expand_name(&tokens[0],out,sizeof out,&used,authority,&ctx)==TC_READY&&used==1&&out[0]=='B');
 /* The stored child view is valid independently of any live child slot. */
 names[1].source.code_sha256[0]='d';used=99;assert(text_cpu_expand_name(&tokens[0],out,sizeof out,&used,authority,&ctx)==TC_STALE&&used==99);names[1].source.code_sha256[0]='b';
 full.live_view_registry=NULL;assert(text_cpu_expand_name(&tokens[0],out,sizeof out,&used,authority,&ctx)==TC_STALE);full.live_view_registry=&registry;
 full.live_text_digest=NULL;assert(text_cpu_expand_name(&tokens[0],out,sizeof out,&used,authority,&ctx)==TC_STALE);full.live_text_digest=digest;
 other.version=1;assert(text_cpu_expand_name(&tokens[0],out,sizeof out,&used,authority,&ctx)==TC_STALE);other.version=2;
 cpu.pc=1;assert(text_cpu_expand_name(&tokens[0],out,sizeof out,&used,authority,&ctx)==TC_STALE);cpu.pc=0;
 vars[20]=-1;assert(text_cpu_expand_name(&tokens[0],out,sizeof out,&used,authority,&ctx)==TC_BAD_ACTOR);vars[20]=1;
 assert(text_cpu_expand_name(&tokens[0],out,0,&used,authority,&ctx)==TC_CAPACITY);
 /* Control 5 reads the real authored verb table and immutable child view. */
 code[2]=5;assert(scumm_full_decode(2,0,code,sizeof code,0,&full,&insn));request.insn=insn;
 assert(text_logic_scan(&scan,tokens,8,&parsed)==TEXT_LOGIC_OK);
 ScummRuntime runtime={0};ScummVerbProvenance provenance={0};VerbAuthority verb={.runtime=&runtime,.provenance=&provenance,.views=&registry,.version=2,.epoch=1};memset(verb.catalog_sha256,'c',64);
 full.live_runtime=&runtime;full.verb_authority=&verb;full.verb_provenance=&provenance;
 runtime.verbs[1].id=1;runtime.verbs[1].name_size=1;provenance.names[1].valid=1;provenance.names[1].view_id=cid;
 char child_hash[65];assert(digest(child,sizeof child,child_hash,NULL));memcpy(other.sha256,child_hash,65);memcpy(slots[1].body_sha256,child_hash,65);memcpy(provenance.names[1].code_sha256,child_hash,65);
 used=99;assert(text_cpu_expand_name(&tokens[0],out,sizeof out,&used,authority,&ctx)==TC_READY&&used==1&&out[0]=='B');
 assert(text_print_plan(&text.current,&request,text_cpu_validate_callsite,&ctx.callsite,&plan)==TP_READY);
 runtime.verbs[1].id=2;assert(text_print_commit(&text.current,&request,text_cpu_validate_callsite,&ctx.callsite,&plan)==TP_STALE);runtime.verbs[1].id=1;
 provenance.names[1].code_sha256[0]=provenance.names[1].code_sha256[0]=='0'?'1':'0';used=99;assert(text_cpu_expand_name(&tokens[0],out,sizeof out,&used,authority,&ctx)==TC_STALE&&used==99);memcpy(provenance.names[1].code_sha256,child_hash,65);
 /* A declared absent name is empty and stops at the first matching slot. */
 ScummVerbNameSource saved=provenance.names[1];provenance.names[1]=(ScummVerbNameSource){0};runtime.verbs[1].name_size=0;
 runtime.verbs[2].id=1;runtime.verbs[2].name_size=1;provenance.names[2]=saved;
 used=99;assert(text_cpu_expand_name(&tokens[0],out,sizeof out,&used,authority,&ctx)==TC_READY&&used==0);
 runtime.verbs[2]=(ScummVerb){0};provenance.names[2]=(ScummVerbNameSource){0};runtime.verbs[1].name_size=1;provenance.names[1]=saved;
 runtime.verbs[1].id=2;used=99;assert(text_cpu_expand_name(&tokens[0],out,sizeof out,&used,authority,&ctx)==TC_READY&&used==0);
 full.verb_authority=NULL;full.verb_provenance=NULL;vars[20]=0;used=99;assert(text_cpu_expand_name(&tokens[0],out,sizeof out,&used,authority,&ctx)==TC_READY&&used==0);
 vars[20]=1;assert(text_cpu_expand_name(&tokens[0],out,sizeof out,&used,authority,&ctx)==TC_NEEDS_NAME);
 return 0;
}
