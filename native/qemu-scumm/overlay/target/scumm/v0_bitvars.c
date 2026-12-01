/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "v0_bitvars.h"
#include "handler_registry.h"
#include <string.h>
static bool hashok(const char *h){if(!h)return false;for(unsigned i=0;i<64;i++)if(!((h[i]>='0'&&h[i]<='9')||(h[i]>='a'&&h[i]<='f')))return false;return h[64]==0;}
static void le64(uint8_t **p,uint64_t x){for(unsigned i=0;i<8;i++)*(*p)++=(uint8_t)(x>>(8*i));}
bool v0_bits_init(V0BitsContext *c,const uint8_t initial[V0_BITS_BYTES],const char hash[65],uint64_t epoch){if(!c||!initial||!hashok(hash)||!epoch)return false;V0BitsContext n={0};memcpy(n.initial,initial,V0_BITS_BYTES);memcpy(n.current,initial,V0_BITS_BYTES);memcpy(n.catalog_sha256,hash,65);n.epoch=epoch;*c=n;return true;}
V0BitsStatus v0_bits_plan(const V0BitsContext *c,const V0BitsRequest *q,V0BitsVerify verify,void *opaque,V0BitsPlan *out){
 if(!c||!q||!out||!verify||!q->code||!hashok(c->catalog_sha256)||!hashok(q->catalog_sha256)||!hashok(q->code_sha256)||q->resolved_count>SCUMM_ARG_MAX)return V0_BITS_INVALID;
 if(q->epoch!=c->epoch||q->generation!=c->generation||strcmp(q->catalog_sha256,c->catalog_sha256)||!verify(q,opaque))return V0_BITS_STALE;
 ScummInsn decoded;if(!scumm_decode_profile(0,SCUMM_DIALECT_CLASSIC,q->code,q->code_size,q->insn.pc,&decoded)||memcmp(&decoded,&q->insn,sizeof decoded)||decoded.op!=S_DECODED_UNIMPLEMENTED||q->resolved_count!=decoded.count)return V0_BITS_INVALID;
 bool set=decoded.handler_id==SCUMM_HANDLER_O_SETBITVAR;if(!set&&decoded.handler_id!=SCUMM_HANDLER_O_GETBITVAR)return V0_BITS_INVALID;
 if(decoded.count!=3||(set&&decoded.arg[0].kind==S_DEST)||(!set&&decoded.arg[0].kind!=S_DEST))return V0_BITS_INVALID;
 for(unsigned i=0;i<decoded.count;i++)if(decoded.arg[i].kind==S_IMM&&q->resolved[i]!=(int32_t)decoded.arg[i].value)return V0_BITS_INVALID;
 unsigned base=set?0:1;uint8_t flag=(uint8_t)q->resolved[base],mask=(uint8_t)q->resolved[base+1],mod=set?(uint8_t)q->resolved[2]:0;if(mask>30)return V0_BITS_SHIFT_PROFILE;
 V0BitsPlan p={0};p.request=*q;memcpy(p.before,c->current,V0_BITS_BYTES);p.flag=flag;p.mask=mask;p.mod=mod;p.is_set=set;p.old_byte=p.new_byte=c->current[flag];
 if(mask<8){uint8_t bit=(uint8_t)(1u<<mask);p.result=(p.old_byte&bit)!=0;if(set)p.new_byte=mod?(uint8_t)(p.old_byte|bit):(uint8_t)(p.old_byte&~bit);}
 if(set&&p.new_byte!=p.old_byte&&c->generation==UINT64_MAX)return V0_BITS_CAPACITY;*out=p;return V0_BITS_OK;
}
V0BitsStatus v0_bits_ready(const V0BitsContext *c,const V0BitsPlan *p,V0BitsVerify verify,void *opaque){if(!c||!p||memcmp(c->current,p->before,V0_BITS_BYTES))return V0_BITS_STALE;V0BitsPlan fresh;V0BitsStatus st=v0_bits_plan(c,&p->request,verify,opaque,&fresh);if(st!=V0_BITS_OK)return st;return memcmp(&fresh,p,sizeof fresh)?V0_BITS_STALE:V0_BITS_OK;}
void v0_bits_apply(V0BitsContext *c,const V0BitsPlan *p){if(p->is_set&&p->new_byte!=p->old_byte){c->current[p->flag]=p->new_byte;c->generation++;}}
V0BitsStatus v0_bits_reset_plan(const V0BitsContext *c,uint64_t epoch,V0BitsReset *out){if(!c||!out||!epoch||epoch<=c->epoch||!hashok(c->catalog_sha256))return V0_BITS_INVALID;if(c->generation==UINT64_MAX)return V0_BITS_CAPACITY;V0BitsReset p={0};memcpy(p.initial,c->initial,V0_BITS_BYTES);memcpy(p.before,c->current,V0_BITS_BYTES);memcpy(p.catalog_sha256,c->catalog_sha256,65);p.old_epoch=c->epoch;p.old_generation=c->generation;p.new_epoch=epoch;*out=p;return V0_BITS_OK;}
bool v0_bits_reset_ready(const V0BitsContext *c,const V0BitsReset *p){return c&&p&&c->epoch==p->old_epoch&&c->generation==p->old_generation&&c->generation!=UINT64_MAX&&p->new_epoch>p->old_epoch&&!memcmp(c->initial,p->initial,V0_BITS_BYTES)&&!memcmp(c->current,p->before,V0_BITS_BYTES)&&!memcmp(c->catalog_sha256,p->catalog_sha256,65);}
void v0_bits_reset_apply(V0BitsContext *c,const V0BitsReset *p){memcpy(c->current,p->initial,V0_BITS_BYTES);c->epoch=p->new_epoch;c->generation++;}
bool v0_bits_snapshot_encode(const V0BitsContext *c,uint8_t *out,size_t size){if(!c||!out||size!=V0_BITS_SNAPSHOT_SIZE||!c->epoch||!hashok(c->catalog_sha256))return false;uint8_t *p=out;memcpy(p,"BTV1",4);p+=4;*p++=0;*p++=0;le64(&p,c->epoch);le64(&p,c->generation);memcpy(p,c->catalog_sha256,64);p+=64;memcpy(p,c->current,V0_BITS_BYTES);return true;}
