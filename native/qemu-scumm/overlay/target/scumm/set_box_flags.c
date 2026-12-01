/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "set_box_flags.h"
#include "handler_registry.h"
#include <limits.h>
#include <string.h>
static bool hashok(const char h[65]){for(unsigned i=0;i<64;i++)if(!((h[i]>='0'&&h[i]<='9')||(h[i]>='a'&&h[i]<='f')))return false;return h[64]==0;}
static void hex(const uint8_t in[32],char out[65]){static const char d[]="0123456789abcdef";for(unsigned i=0;i<32;i++){out[2*i]=d[in[i]>>4];out[2*i+1]=d[in[i]&15];}out[64]=0;}
BoxFlagsStatus box_flags_plan(const ActorGeometryContext *c,const ActorLogicState *a,const FullResourceEntry *r,const BoxFlagsRequest *q,BoxFlagsVerify callsite,void *callsite_opaque,ActorGeometryVerifyRoom verify,void *verify_opaque,BoxFlagsPlan *out){
 if(!c||!a||!r||!q||!callsite||!verify||!out||!q->code||!hashok(q->catalog_sha256)||!hashok(q->code_sha256)||(q->version!=1&&q->version!=2)||q->dialect!=ACTOR_LOGIC_CLASSIC)return BOX_FLAGS_INVALID;
 if(q->actor_epoch!=a->reset_epoch||!callsite(q,callsite_opaque))return BOX_FLAGS_STALE;
 ScummInsn insn;if(!scumm_decode_profile(q->version,q->dialect,q->code,q->code_size,q->insn.pc,&insn)||memcmp(&insn,&q->insn,sizeof insn)||insn.op!=S_DECODED_UNIMPLEMENTED||insn.handler_id!=SCUMM_HANDLER_O3_SETBOXFLAGS||insn.count!=2||q->resolved_count!=2||insn.arg[1].kind!=S_IMM||q->resolved[1]!=(int32_t)insn.arg[1].value||(insn.arg[0].kind==S_IMM&&q->resolved[0]!=(int32_t)insn.arg[0].value))return BOX_FLAGS_INVALID;
 char hash[65];hex(r->identity.sha256,hash);
 if(!a->room_context_known||a->current_room!=c->room||a->room_generation!=c->room_generation||a->box_count!=c->box_count||memcmp(a->room_sha256,c->resource_sha256,65)||c->box_count>255||!hashok(c->resource_sha256)||r->kind!=FULL_RESOURCE_ROOM||r->id!=c->resource_id||r->backing!=FULL_RESOURCE_BACKING_AVAILABLE||!r->resident||!r->bytes||r->identity.view_id!=c->resource_view_id||r->identity.generation!=c->resource_generation||memcmp(hash,c->resource_sha256,65)||r->size<28||r->size>65535||((size_t)r->bytes[0]|((size_t)r->bytes[1]<<8))!=r->size||!verify(r->bytes,r->size,c->resource_sha256,verify_opaque))return BOX_FLAGS_CONTEXT_REQUIRED;
 size_t off=r->bytes[21],count=c->box_count;if(off<28||off>=r->size||r->bytes[off]!=count||count>(r->size-off-1)/8||count*(count+1)>r->size-off-1-count*8)return BOX_FLAGS_CONTEXT_REQUIRED;
 for(size_t i=0;i<count;i++)if(c->initial_flags[i]!=r->bytes[off+1+i*8+7])return BOX_FLAGS_CONTEXT_REQUIRED;
 BoxFlagsPlan p={0};p.request=*q;p.before=*c;int32_t box=q->resolved[0];
 if(box==255){p.source_noop=true;*out=p;return BOX_FLAGS_OK;}
 if(box==(int32_t)count&&count>0){box--;p.clamped=true;}
 if(box<0||(uint32_t)box>=count)return BOX_FLAGS_RANGE;
 p.index=(uint16_t)box;p.before_flag=c->flags[box];p.after_flag=(uint8_t)q->resolved[1];p.changed=p.before_flag!=p.after_flag;*out=p;return BOX_FLAGS_OK;
}
BoxFlagsStatus box_flags_ready(const ActorGeometryContext *c,const ActorLogicState *a,const FullResourceEntry *r,const BoxFlagsPlan *p,BoxFlagsVerify callsite,void *co,ActorGeometryVerifyRoom verify,void *vo){
 if(!c||!p||memcmp(c,&p->before,sizeof *c))return BOX_FLAGS_STALE;BoxFlagsPlan fresh;BoxFlagsStatus st=box_flags_plan(c,a,r,&p->request,callsite,co,verify,vo,&fresh);if(st!=BOX_FLAGS_OK)return st;return memcmp(&fresh,p,sizeof fresh)?BOX_FLAGS_STALE:BOX_FLAGS_OK;
}
void box_flags_apply(ActorGeometryContext *c,const BoxFlagsPlan *p){if(p->changed)c->flags[p->index]=p->after_flag;}
