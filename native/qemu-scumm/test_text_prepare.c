/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Portable authored bytes; injected verifier is not source authentication. */
#include "overlay/target/scumm/text_print.h"
#include "overlay/target/scumm/handler_registry.h"
#include <assert.h>
#include <string.h>
#include <stdio.h>
static bool allowed=true;
typedef struct FixtureBindings {int32_t vars[256],ego;} FixtureBindings;
/* This independently re-decodes the current bytes and resolves the actual
 * fixture operands; hashes are advisory here, not cryptographic proof. */
static bool verified(const TextPrintRequest *q,void *opaque){
 const FixtureBindings *b=opaque;ScummInsn actual;
 if(!allowed||!scumm_decode_profile(q->version,q->dialect,q->code,q->code_size,q->insn.pc,&actual))return false;
 if(actual.pc!=q->insn.pc||actual.next!=q->insn.next||actual.size!=q->insn.size||actual.payload_pc!=q->insn.payload_pc||actual.payload_size!=q->insn.payload_size||actual.handler_id!=q->insn.handler_id||actual.opcode!=q->insn.opcode||actual.count!=q->insn.count)return false;
 for(unsigned i=0;i<actual.count;i++)if(actual.arg[i].kind!=q->insn.arg[i].kind||actual.arg[i].value!=q->insn.arg[i].value||actual.arg[i].width!=q->insn.arg[i].width)return false;
 int32_t actor;if(actual.handler_id==SCUMM_HANDLER_O5_PRINTEGO||actual.handler_id==SCUMM_HANDLER_O_PRINTEGO)actor=b->ego;
 else if(actual.count!=1)return false;
 else if(actual.arg[0].kind==S_VAR)actor=b->vars[actual.arg[0].value];
 else if(actual.arg[0].kind==S_IMM)actor=actual.arg[0].value;
 else return false;
 return actor==q->resolved_actor;
}
static void request(TextPrintRequest *q,unsigned version,const uint8_t *code,size_t size,const uint8_t *rooms){
 memset(q,0,sizeof(*q));q->version=version;q->dialect=TEXT_CLASSIC;q->enhancements_disabled=true;q->translation_disabled=true;q->plain_conversion_profile=true;
 q->room_known=true;q->current_room=2;q->actor_count=3;q->actor_rooms=rooms;q->epoch=7;q->actor_generation=8;q->slot=2;q->slot_generation=42;q->resolved_actor=1;q->screen_width=320;
 q->code=code;q->code_size=size;q->source.kind=3;q->source.id=1;q->source.body_size=size;memset(q->source.code_sha256,'a',64);memset(q->source.resource_sha256,'b',64);
 assert(scumm_decode_profile(version,SCUMM_DIALECT_CLASSIC,code,size,0,&q->insn));
 if(q->insn.handler_id==SCUMM_HANDLER_O5_PRINTEGO||q->insn.handler_id==SCUMM_HANDLER_O_PRINTEGO||(q->insn.count&&q->insn.arg[0].kind==S_VAR))q->resolved_actor=257;
}
#include "overlay/target/scumm/text_prepare.h"
static bool prepare_verified(const TextPrepareRequest *q,void *opaque){FixtureBindings *b=opaque;return q->variables==b->vars&&q->variable_generation==9&&q->slot_color_generation==11&&verified(&q->print,opaque);}
int main(void){uint8_t rooms[]={0,1,2};FixtureBindings bindings={.ego=255};bindings.vars[1]=257;bindings.vars[20]=-123;TextPrintState s={.epoch=7,.generation=5,.actor_to_print=2};memset(s.charset,'X',512);TextPrepareRequest r={.variables=bindings.vars,.variable_count=256,.variable_generation=9,.platform_profile=1,.game_known=1,.demo_known=1,.slot_color_before=3,.slot_color_generation=11};TextPreparePlan p,old;
 const uint8_t narrator[]={0x14,255,'A',4,20,0};request(&r.print,2,narrator,sizeof narrator,rooms);r.print.resolved_actor=255;assert(text_prepare_plan(&s,&r,prepare_verified,&bindings,&p)==PREP_READY);assert(p.after.actor_to_print==255&&!memcmp(p.after.charset,"A-123",5)&&p.after.charset[5]==0&&p.after.charset[6]=='X'&&p.after.text_size==4&&p.after.source_slot_generation==42);assert(s.generation==5&&s.charset[0]=='X');
 old=p;r.variable_count=65537;assert(text_prepare_plan(&s,&r,prepare_verified,&bindings,&p)==PREP_INVALID&&!memcmp(&p,&old,sizeof p));r.variable_count=20;assert(text_prepare_plan(&s,&r,prepare_verified,&bindings,&p)==PREP_BAD_VARIABLE&&!memcmp(&p,&old,sizeof p));r.variable_count=256;r.variable_generation=8;assert(text_prepare_plan(&s,&r,prepare_verified,&bindings,&p)==PREP_STALE&&!memcmp(&p,&old,sizeof p));r.variable_generation=9;
 for(unsigned version=1;version<=2;version++){r.maniac=1;r.demo=1;request(&r.print,version,narrator,sizeof narrator,rooms);r.print.resolved_actor=255;assert(text_prepare_plan(&s,&r,prepare_verified,&bindings,&p)==PREP_READY&&p.slot_color_assigned&&p.slot_color_after==(version==1?1:15));}r.maniac=0;r.demo=0;
 const uint8_t actorvar[]={0x94,1,'B',1,0};request(&r.print,2,actorvar,sizeof actorvar,rooms);assert(text_prepare_plan(&s,&r,prepare_verified,&bindings,&p)==PREP_READY&&p.after.actor_to_print==1&&p.after.charset[0]=='B'&&p.after.charset[1]==255&&p.after.charset[2]==1);
 for(unsigned c=5;c<=6;c++){uint8_t input[]={0x14,255,'A',(uint8_t)c,1,0};request(&r.print,2,input,sizeof input,rooms);r.print.resolved_actor=255;old=p;assert(text_prepare_plan(&s,&r,prepare_verified,&bindings,&p)==(TextPrepareStatus)(PREP_VERB+c-5)&&!memcmp(&p,&old,sizeof p));}
 r.maniac=1;const uint8_t v0var[]={0x94,1,'Z',0};request(&r.print,0,v0var,sizeof v0var,rooms);assert(r.print.insn.count==1&&r.print.insn.arg[0].kind==S_VAR&&r.print.resolved_actor==257);assert(text_prepare_plan(&s,&r,prepare_verified,&bindings,&p)==PREP_READY&&p.after.actor_to_print==1);
 const uint8_t v0direct[]={0x14,1,'Z',0};request(&r.print,0,v0direct,sizeof v0direct,rooms);assert(r.print.insn.count==1&&r.print.insn.arg[0].kind==S_IMM&&r.print.resolved_actor==1);assert(text_prepare_plan(&s,&r,prepare_verified,&bindings,&p)==PREP_READY&&p.after.actor_to_print==1);
 const uint8_t v0[]={0x0d,'A',4,7,0};request(&r.print,0,v0,sizeof v0,rooms);r.print.resolved_actor=255;assert(text_prepare_plan(&s,&r,prepare_verified,&bindings,&p)==PREP_READY&&p.after.actor_to_print==255&&p.after.charset[0]=='A'&&p.after.charset[1]==4&&p.after.charset[2]==7&&p.after.text_size==4&&p.slot_color_assigned&&p.slot_color_after==14);
 r.print.insn.payload_size++;old=p;assert(text_prepare_plan(&s,&r,prepare_verified,&bindings,&p)==PREP_STALE&&!memcmp(&p,&old,sizeof p));return 0;}
