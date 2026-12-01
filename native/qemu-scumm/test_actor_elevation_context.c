/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/actor_elevation_context.h"
#include <assert.h>
#include <string.h>
static bool verify(const ActorElevationRequest *q,void *opaque){ScummInsn i;if(opaque!=q->code||!scumm_decode_profile(2,0,q->code,q->code_size,0,&i))return false;return i.handler_id==q->insn.handler_id&&i.pc==q->insn.pc&&i.next==q->insn.next&&q->source.slot_generation==9&&q->source.source_id==1&&q->actor_id==(int32_t)i.arg[q->set?0:1].value&&(!q->set||q->operand==(int32_t)i.arg[1].value);}
typedef struct Bind {const uint8_t *code;size_t size;int32_t *vars;} Bind;
static bool verify_vars(const ActorElevationRequest *q,void *opaque){Bind *b=opaque;ScummInsn i;if(q->code!=b->code||q->code_size!=b->size||!scumm_decode_profile(2,0,b->code,b->size,0,&i)||i.handler_id!=q->insn.handler_id)return false;return i.arg[0].kind==S_IMM&&i.arg[1].kind==S_VAR&&q->actor_id==(int32_t)i.arg[0].value&&q->operand==b->vars[i.arg[1].value]&&q->source.slot_generation==9;}
static ActorElevationRequest req(const uint8_t *code,size_t size,const char *hash,bool set,int32_t actor,int32_t value){ActorElevationRequest q={.code=code,.code_size=size,.epoch=1,.actor_epoch=5,.actor_generation=3,.actor_id=actor,.operand=value,.set=set};q.source.kind=3;q.source.source_id=1;q.source.slot_generation=9;memcpy(q.source.code_sha256,hash,65);memcpy(q.source.catalog_sha256,hash,65);assert(scumm_decode_profile(2,0,code,size,0,&q.insn));return q;}
int main(void){
 char hash[65];memset(hash,'a',64);hash[64]=0;ActorLogicActor actors[2]={0};actors[1].generation=3;ActorLogicState state={.actors=actors,.actor_count=2,.reset_epoch=5};int32_t initial[2]={0,400};ActorElevationContext c;assert(actor_elevation_init(&c,&state,2,0,hash,initial,2,1));assert(!actor_elevation_init(&c,&state,0,0,hash,initial,2,1));
 const uint8_t set[]={0x3d,1,255};ActorElevationRequest q=req(set,sizeof set,hash,true,1,255);ActorElevationPlan p,old;memset(&p,0x5a,sizeof p);old=p;
 assert(actor_elevation_plan(&c,&q,verify,(void *)set,&p)==AE_READY&&p.result.before==400&&p.result.value==-1&&!p.result.redraw_before&&p.result.redraw_after);assert(c.current[1]==400&&!actors[1].need_redraw);
 assert(actor_elevation_commit(&c,&q,verify,(void *)set,&p)==AE_READY&&c.current[1]==-1&&actors[1].need_redraw&&c.generation==1);
 q.generation=1;assert(actor_elevation_plan(&c,&q,verify,(void *)set,&p)==AE_READY&&p.result.status==AQ_UNCHANGED);assert(actor_elevation_commit(&c,&q,verify,(void *)set,&p)==AE_READY&&c.generation==1);
 const uint8_t get[]={0x06,40,1};q=req(get,sizeof get,hash,false,1,0);q.generation=1;assert(actor_elevation_plan(&c,&q,verify,(void *)get,&p)==AE_READY&&p.result.value==-1);
 uint8_t bytes[12];assert(actor_elevation_snapshot(&c,bytes,sizeof bytes));assert(bytes[0]==2&&bytes[8]==255&&bytes[11]==255);assert(!actor_elevation_snapshot(&c,bytes,11));
 const uint8_t get_bad[]={0x06,40,255};ActorElevationRequest bad=req(get_bad,sizeof get_bad,hash,false,255,0);bad.generation=1;p=old;assert(actor_elevation_plan(&c,&bad,verify,(void *)get_bad,&p)==AE_BAD_ACTOR&&!memcmp(&p,&old,sizeof p));q.actor_epoch++;assert(actor_elevation_plan(&c,&q,verify,(void *)get,&p)==AE_STALE&&!memcmp(&p,&old,sizeof p));q.actor_epoch--;
 assert(actor_elevation_reset(&c,2)&&c.current[1]==400&&c.generation==2);assert(!actor_elevation_reset(&c,2));assert(actors[1].need_redraw); /* actor reset is external */
 int32_t vars[64]={0};vars[50]=65537;const uint8_t set_var[]={0x7d,1,50};Bind bind={set_var,sizeof set_var,vars};ActorElevationRequest wide=req(set_var,sizeof set_var,hash,true,1,65537);wide.epoch=2;wide.generation=2;assert(actor_elevation_plan(&c,&wide,verify_vars,&bind,&p)==AE_READY&&p.result.value==1);ActorElevationPlan saved=p;vars[50]=-1;assert(actor_elevation_commit(&c,&wide,verify_vars,&bind,&saved)==AE_STALE&&c.current[1]==400);vars[50]=65537;
 q=req(set,sizeof set,hash,true,1,255);q.epoch=2;q.generation=2;assert(actor_elevation_plan(&c,&q,verify,(void *)set,&p)==AE_READY);actors[1].generation++;q.actor_generation++;assert(actor_elevation_commit(&c,&q,verify,(void *)set,&p)==AE_STALE&&c.current[1]==400);return 0;
}
