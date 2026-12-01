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
int main(void){
 uint8_t rooms[]={0,1,2,0,0};FixtureBindings bindings={.ego=257};bindings.vars[1]=257;bindings.vars[40]=257;TextPrintRequest q;TextPrintState s={.epoch=7,.generation=5,.actor_to_print=2,.xpos=12,.ypos=13,.right=14,.center=true,.overhead=true};memset(s.charset,'X',512);
 const uint8_t v2[]={0x94,1,'A',0xc2,'@',0};request(&q,2,v2,sizeof v2,rooms);
 TextPrintPlan p;assert(text_print_plan(&s,&q,verified,&bindings,&p)==TP_READY);
 assert(p.after.actor_to_print==1&&p.after.xpos==0&&p.after.ypos==0&&p.after.right==319&&!p.after.center&&!p.after.overhead);
 assert(!memcmp(p.after.charset,"AB ",3)&&p.after.charset[3]==0&&p.after.charset[4]=='X'&&p.after.text_start==2&&p.after.text_size==4&&p.after.source.kind==3&&p.after.source_slot==2&&p.after.source_slot_generation==42);
 TextPrintPlan bad=p;bad.after.charset[0]='Z';assert(text_print_commit(&s,&q,verified,&bindings,&bad)==TP_STALE&&s.generation==5);
 q.slot_generation++;assert(text_print_commit(&s,&q,verified,&bindings,&p)==TP_STALE&&s.generation==5);q.slot_generation--;
 allowed=false;assert(text_print_commit(&s,&q,verified,&bindings,&p)==TP_STALE&&s.generation==5);allowed=true;
 assert(text_print_commit(&s,&q,verified,&bindings,&p)==TP_READY&&s.generation==6&&s.charset[4]=='X');
 assert(text_print_commit(&s,&q,verified,&bindings,&p)==TP_STALE);
 const uint8_t v0[]={0x14,1,'/',0};request(&q,0,v0,sizeof v0,rooms);s.epoch=7;
 assert(text_print_plan(&s,&q,verified,&bindings,&p)==TP_READY&&p.after.charset[0]==13&&p.after.charset[1]==0&&p.after.text_size==2);
 const uint8_t v0_literal4[]={0x14,4,'A',4,7,0};request(&q,0,v0_literal4,sizeof v0_literal4,rooms);
 assert(q.insn.handler_id==SCUMM_HANDLER_O_PRINT&&q.insn.count==1&&q.insn.arg[0].kind==S_IMM&&q.insn.arg[0].value==4&&q.insn.payload_pc==2&&q.insn.payload_size==3);
 q.actor_count=5;q.resolved_actor=4;
 assert(text_print_plan(&s,&q,verified,&bindings,&p)==TP_READY&&p.after.actor_to_print==4);
 const uint8_t v0_variable40[]={0x94,40,'A',4,7,0};request(&q,0,v0_variable40,sizeof v0_variable40,rooms);
 assert(q.insn.handler_id==SCUMM_HANDLER_O5_PRINT&&q.insn.count==1&&q.insn.arg[0].kind==S_VAR&&q.insn.arg[0].width==1&&q.insn.arg[0].value==40&&q.insn.payload_pc==2&&q.insn.payload_size==3&&q.resolved_actor==257);
 assert(text_print_plan(&s,&q,verified,&bindings,&p)==TP_READY&&p.after.actor_to_print==1);
 const uint8_t v0_alias_2e[]={0x2e,4,'A',4,7,0};request(&q,0,v0_alias_2e,sizeof v0_alias_2e,rooms);
 assert(q.insn.handler_id==SCUMM_HANDLER_O_PRINT&&q.insn.count==1&&q.insn.arg[0].kind==S_IMM&&q.insn.arg[0].value==4&&q.insn.payload_pc==2&&q.insn.payload_size==3);
 q.actor_count=5;q.resolved_actor=4;
 assert(text_print_plan(&s,&q,verified,&bindings,&p)==TP_READY&&p.after.actor_to_print==4);
 const uint8_t v0_alias_ae[]={0xae,4,'A',4,7,0};request(&q,0,v0_alias_ae,sizeof v0_alias_ae,rooms);
 assert(q.insn.handler_id==SCUMM_HANDLER_O_PRINT&&q.insn.count==1&&q.insn.arg[0].kind==S_IMM&&q.insn.arg[0].value==4&&q.insn.payload_pc==2&&q.insn.payload_size==3);
 q.actor_count=5;q.resolved_actor=4;
 assert(text_print_plan(&s,&q,verified,&bindings,&p)==TP_READY&&p.after.actor_to_print==4);
 const uint8_t v0_ego_75[]={0x75,'A',0};request(&q,0,v0_ego_75,sizeof v0_ego_75,rooms);
 assert(q.insn.handler_id==SCUMM_HANDLER_O_PRINTEGO&&q.insn.count==0&&q.insn.payload_pc==1&&q.insn.payload_size==1&&q.resolved_actor==257);
 assert(text_print_plan(&s,&q,verified,&bindings,&p)==TP_READY&&p.after.actor_to_print==1);
 const uint8_t atspace[]={0x14,1,0xc0,'B',0};request(&q,2,atspace,sizeof atspace,rooms);
 assert(text_print_plan(&s,&q,verified,&bindings,&p)==TP_READY&&p.after.charset[0]==' '&&p.after.charset[1]=='B'&&p.after.charset[2]==0&&p.after.charset[3]==0&&p.after.charset[4]=='X');
 uint8_t boundary[514];boundary[0]=0x14;boundary[1]=1;memset(boundary+2,'Q',511);boundary[513]=0;
 request(&q,2,boundary,sizeof boundary,rooms);assert(text_print_plan(&s,&q,verified,&bindings,&p)==TP_READY&&p.after.charset[510]=='Q'&&p.after.charset[511]==0);
 const uint8_t ego2[]={0xd8,'A',0};request(&q,2,ego2,sizeof ego2,rooms);
 assert(text_print_plan(&s,&q,verified,&bindings,&p)==TP_READY&&p.after.actor_to_print==1&&p.after.text_size==2);
 q.insn.payload_size--;assert(text_print_plan(&s,&q,verified,&bindings,&p)==TP_STALE);
 const uint8_t ego0[]={0x0d,'Z',0};request(&q,0,ego0,sizeof ego0,rooms);
 assert(text_print_plan(&s,&q,verified,&bindings,&p)==TP_READY&&p.after.charset[0]=='Z');
 const uint8_t zero0[]={0x14,1,0x80,'Z',0};request(&q,0,zero0,sizeof zero0,rooms);
 assert(text_print_plan(&s,&q,verified,&bindings,&p)==TP_READY&&p.after.charset[0]==0&&p.after.charset[1]==s.charset[1]);
 const uint8_t string7[]={0x14,1,7,14,0};request(&q,2,string7,sizeof string7,rooms);
 bindings.vars[14]=65;bindings.vars[15]=64;bindings.vars[16]=256;q.variables=bindings.vars;q.variable_count=128;
 assert(text_print_plan(&s,&q,verified,&bindings,&p)==TP_READY&&p.after.charset[0]=='A'&&p.after.charset[1]==0);
 bindings.vars[14]=-1;assert(text_print_plan(&s,&q,verified,&bindings,&p)==TP_READY&&p.after.charset[0]==255);
 q.variable_count=15;bindings.vars[14]=65;assert(text_print_plan(&s,&q,verified,&bindings,&p)==TP_BAD_VARIABLE&&!memcmp(p.after.charset,s.charset,512));
 q.variables=NULL;q.variable_count=0;assert(text_print_plan(&s,&q,verified,&bindings,&p)==TP_NEEDS_VARIABLE);
 const uint8_t control[]={0x14,1,'A',4,7,0};request(&q,2,control,sizeof control,rooms);
 q.variables=bindings.vars;q.variable_count=128;bindings.vars[7]=0;
 assert(text_print_plan(&s,&q,verified,&bindings,&p)==TP_READY&&!memcmp(p.after.charset,"A0",2)&&p.after.charset[2]==0);
 q.actor_rooms=(const uint8_t[]){0,2,2};assert(text_print_plan(&s,&q,verified,&bindings,&p)==TP_NEEDS_IN_ROOM_TALK);
 request(&q,2,ego2,sizeof ego2,rooms);q.resolved_actor=3;bindings.ego=3;assert(text_print_plan(&s,&q,verified,&bindings,&p)==TP_BAD_ACTOR);
 q.resolved_actor=255;bindings.ego=255;assert(text_print_plan(&s,&q,verified,&bindings,&p)==TP_NEEDS_NARRATOR);
 q.plain_conversion_profile=false;assert(text_print_plan(&s,&q,verified,&bindings,&p)==TP_NEEDS_PROFILE&&!memcmp(p.after.charset,s.charset,512)&&p.after.generation==s.generation);
 puts("text print staged source path passed");
}
