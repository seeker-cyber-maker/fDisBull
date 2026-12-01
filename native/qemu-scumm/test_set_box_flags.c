/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "set_box_flags.h"
#include <assert.h>
#include <string.h>
static uint8_t room[51];
typedef struct Binding {const uint8_t *code;size_t size;int32_t var;uint64_t slot_generation;} Binding;
static bool callsite(const BoxFlagsRequest *q,void *opaque){Binding *b=opaque;return q->code==b->code&&q->code_size==b->size&&q->slot_generation==b->slot_generation&&q->view_id==1&&q->resolved[0]==b->var;}
static bool verify(const uint8_t *bytes,size_t size,const char *hash,void *opaque){(void)opaque;return size==sizeof room&&hash[0]=='c'&&!memcmp(bytes,room,size);}
static BoxFlagsRequest request(Binding *b,unsigned version,int32_t box){BoxFlagsRequest q={.version=version,.code=b->code,.code_size=b->size,.resolved_count=2,.view_id=1,.slot_generation=b->slot_generation};memset(q.catalog_sha256,'a',64);memset(q.code_sha256,'b',64);assert(scumm_decode_profile(version,0,q.code,q.code_size,0,&q.insn));q.resolved[0]=box;q.resolved[1]=q.insn.arg[1].value;return q;}
int main(void){room[0]=sizeof room;room[21]=28;room[28]=2;room[36]=4;room[44]=8;ActorLogicState actor={.room_context_known=true,.current_room=4,.room_generation=2,.box_count=2};memset(actor.room_sha256,'c',64);
 ActorGeometryContext geo={.room=4,.resource_id=4,.resource_view_id=12,.room_generation=2,.resource_generation=5,.box_count=2};memset(geo.resource_sha256,'c',64);geo.flags[0]=geo.initial_flags[0]=4;geo.flags[1]=geo.initial_flags[1]=8;
 FullResourceEntry res={.kind=FULL_RESOURCE_ROOM,.id=4,.backing=FULL_RESOURCE_BACKING_AVAILABLE,.resident=1,.bytes=room,.size=sizeof room,.identity={.view_id=12,.generation=5}};memset(res.identity.sha256,0xcc,32);
 const uint8_t code[]={0xb0,40,128};Binding b={.code=code,.size=sizeof code,.slot_generation=3,.var=0};BoxFlagsRequest q=request(&b,2,0);BoxFlagsPlan p;
 assert(box_flags_plan(&geo,&actor,&res,&q,callsite,&b,verify,NULL,&p)==BOX_FLAGS_OK&&p.changed&&p.index==0&&p.before_flag==4&&p.after_flag==128);assert(box_flags_ready(&geo,&actor,&res,&p,callsite,&b,verify,NULL)==BOX_FLAGS_OK);box_flags_apply(&geo,&p);assert(geo.flags[0]==128&&room[36]==4);assert(box_flags_ready(&geo,&actor,&res,&p,callsite,&b,verify,NULL)==BOX_FLAGS_STALE);
 q=request(&b,1,0);assert(box_flags_plan(&geo,&actor,&res,&q,callsite,&b,verify,NULL,&p)==BOX_FLAGS_OK&&!p.changed);
 b.var=2;q=request(&b,2,2);assert(box_flags_plan(&geo,&actor,&res,&q,callsite,&b,verify,NULL,&p)==BOX_FLAGS_OK&&p.clamped&&p.index==1&&p.before_flag==8);box_flags_apply(&geo,&p);assert(geo.flags[1]==128);
 const uint8_t direct[]={0x30,1,128};Binding direct_binding={.code=direct,.size=sizeof direct,.slot_generation=3,.var=1};BoxFlagsRequest direct_q=request(&direct_binding,1,1);assert(box_flags_plan(&geo,&actor,&res,&direct_q,callsite,&direct_binding,verify,NULL,&p)==BOX_FLAGS_OK&&!p.changed&&p.index==1);
 b.var=255;q=request(&b,2,255);assert(box_flags_plan(&geo,&actor,&res,&q,callsite,&b,verify,NULL,&p)==BOX_FLAGS_OK&&p.source_noop&&!p.changed);
 const int32_t bad[]={-1,3,256,511};for(unsigned i=0;i<sizeof bad/sizeof bad[0];i++){b.var=bad[i];q=request(&b,2,b.var);BoxFlagsPlan sentinel=p;assert(box_flags_plan(&geo,&actor,&res,&q,callsite,&b,verify,NULL,&p)==BOX_FLAGS_RANGE&&!memcmp(&p,&sentinel,sizeof p));}
 b.var=0;q=request(&b,2,0);res.resident=0;assert(box_flags_plan(&geo,&actor,&res,&q,callsite,&b,verify,NULL,&p)==BOX_FLAGS_CONTEXT_REQUIRED);res.resident=1;
 res.identity.generation++;assert(box_flags_plan(&geo,&actor,&res,&q,callsite,&b,verify,NULL,&p)==BOX_FLAGS_CONTEXT_REQUIRED);res.identity.generation--;
 actor.room_generation++;assert(box_flags_plan(&geo,&actor,&res,&q,callsite,&b,verify,NULL,&p)==BOX_FLAGS_CONTEXT_REQUIRED);actor.room_generation--;
 b.slot_generation++;assert(box_flags_plan(&geo,&actor,&res,&q,callsite,&b,verify,NULL,&p)==BOX_FLAGS_STALE);b.slot_generation--;
 geo.initial_flags[0]=99;assert(box_flags_plan(&geo,&actor,&res,&q,callsite,&b,verify,NULL,&p)==BOX_FLAGS_CONTEXT_REQUIRED);geo.initial_flags[0]=4;
 room[28]=0;geo.box_count=actor.box_count=0;assert(box_flags_plan(&geo,&actor,&res,&q,callsite,&b,verify,NULL,&p)==BOX_FLAGS_RANGE);
 return 0;}
