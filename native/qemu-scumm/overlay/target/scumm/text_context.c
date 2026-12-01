/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "text_context.h"
#include <string.h>
static void le(uint8_t **p,uint64_t x,unsigned n){for(unsigned i=0;i<n;i++)*(*p)++=(uint8_t)(x>>(8*i));}
static bool hash_ok(const char *h){if(h[64])return false;for(unsigned i=0;i<64;i++)if(!((h[i]>='0'&&h[i]<='9')||(h[i]>='a'&&h[i]<='f')))return false;return true;}
bool text_context_snapshot_encode(const TextPrintContext *c,TextContextHash hash,void *opaque,uint8_t *out,size_t size){
 if(!c||!hash||!out||size<SCUMM_TEXT_SNAPSHOT_SIZE||!c->plain_conversion_profile||!c->enhancements_disabled||!c->translation_disabled)return false;
 const TextPrintState *s=&c->current;const TextLogicSource *v=&s->source;char digest[65];
 if(s->has_source&&(v->kind!=3||!v->id||!hash_ok(v->code_sha256)||!hash_ok(v->resource_sha256)||
   s->instruction_pc>=v->body_size||s->text_start<=s->instruction_pc||!s->text_size||s->text_start>v->body_size||s->text_size>v->body_size-s->text_start))return false;
 if(!hash(s->charset,sizeof s->charset,digest,opaque)||!hash_ok(digest))return false;
 uint8_t *p=out;*p++=1;le(&p,s->epoch,8);le(&p,s->generation,8);*p++=s->actor_to_print;
 le(&p,(uint16_t)s->xpos,2);le(&p,(uint16_t)s->ypos,2);le(&p,(uint16_t)s->right,2);*p++=s->center;*p++=s->overhead;*p++=s->has_source;for(unsigned i=0;i<32;i++){unsigned a=digest[2*i],b=digest[2*i+1];*p++=(uint8_t)(((a<='9'?a-'0':a-'a'+10)<<4)|(b<='9'?b-'0':b-'a'+10));}
 if(s->has_source){*p++=v->kind;*p++=v->resource_kind;le(&p,v->id,4);le(&p,v->resource_id,4);le(&p,v->entry_id,4);le(&p,v->body_offset,4);le(&p,v->body_size,4);memcpy(p,v->code_sha256,64);p+=64;memcpy(p,v->resource_sha256,64);p+=64;le(&p,s->instruction_pc,4);le(&p,s->text_start,4);le(&p,s->text_size,4);le(&p,s->source_slot,2);le(&p,s->source_slot_generation,8);}else{memset(p,0,172);p+=172;}
 return (size_t)(p-out)==SCUMM_TEXT_SNAPSHOT_SIZE;
}
bool text_context_reset(TextPrintContext *c,uint64_t epoch){if(!c||epoch<=c->current.epoch||c->current.generation==UINT64_MAX)return false;uint64_t gen=c->current.generation+1;c->current=c->initial;c->current.epoch=epoch;c->current.generation=gen;return true;}
