/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "object_context_snapshot_v3.h"
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
static bool hash_ok(const char *s){if(!s||s[64])return false;for(unsigned i=0;i<64;i++)if(!((s[i]>='0'&&s[i]<='9')||(s[i]>='a'&&s[i]<='f')))return false;return true;}
static void le(uint8_t **p,uint64_t v,unsigned n){for(unsigned i=0;i<n;i++){*(*p)++=(uint8_t)v;v>>=8;}}
size_t object_context_snapshot_v3_size(const ObjectContextRuntime *r,size_t n){
 if(!r||n!=r->table_capacity||n>(SIZE_MAX-107)/2||r->inventory_capacity>(SIZE_MAX-107-n*2)/4||
    r->row_count>(SIZE_MAX-107-n*2-r->inventory_capacity*4)/245)return 0;
 return 107+n*2+(size_t)r->inventory_capacity*4+(size_t)r->row_count*245;
}
bool object_context_snapshot_v3_encode(const ObjectContextRuntime *r,const uint8_t *owner,const uint8_t *state,
 size_t n,FullResourceDigestBytes digest,void *opaque,uint8_t *out,size_t size){
 size_t need=object_context_snapshot_v3_size(r,n);if(!need||!out||size<need||!digest||!hash_ok(r->catalog_sha256)||
  (n&&(!owner||!state))||(r->row_count&&!r->rows)||(r->inventory_capacity&&!r->inventory_ids)||
  r->version>2||r->dialect>2||r->old_bundle>1||r->local_complete>1||r->inventory_complete>1||r->row_count>r->row_capacity||
  r->global_object_count<0||(size_t)r->global_object_count!=n)return false;
 /* Stage bytes so a digest callback failure leaves caller output untouched. */
 uint8_t *tmp=malloc(need);if(!tmp)return false;uint8_t *p=tmp;
 memcpy(p,"OCTX",4);p+=4;*p++=3;*p++=r->version;*p++=r->dialect;*p++=r->old_bundle;*p++=r->local_complete;*p++=r->inventory_complete;
 le(&p,r->epoch,8);le(&p,r->mutation_generation,8);le(&p,(uint32_t)r->global_object_count,4);
 le(&p,r->inventory_capacity,4);le(&p,r->inventory_count,4);le(&p,r->row_count,4);memcpy(p,r->catalog_sha256,65);p+=65;
 for(size_t i=0;i<n;i++){*p++=owner[i];*p++=state[i];}
 for(uint32_t i=0;i<r->inventory_capacity;i++)le(&p,(uint32_t)r->inventory_ids[i],4);
 for(uint32_t i=0;i<r->row_count;i++){
  const ObjectContextEntry *e=&r->rows[i];char copy[65]={0};
  if(e->bytes_available&&(!e->bytes||e->source_size<13||e->source_version!=r->version||e->source_dialect!=r->dialect||e->source_old_bundle!=r->old_bundle||
     !hash_ok(e->source_sha256)||!hash_ok(e->span_sha256)||!digest(e->bytes,e->source_size,copy,opaque)||!hash_ok(copy))){free(tmp);return false;}
  *p++=e->copy_kind;le(&p,(uint32_t)e->object.id,4);*p++=(uint8_t)e->object.kind;le(&p,e->object.local_slot,2);
  *p++=e->object.local_present;*p++=e->object.floating;*p++=e->bytes_available;le(&p,e->source_kind,4);le(&p,(uint32_t)e->source_id,4);
  le(&p,e->source_view_id,8);le(&p,e->source_generation,8);le(&p,e->source_offset,4);le(&p,e->source_size,4);le(&p,e->source_local_slot,2);*p++=e->source_version;*p++=e->source_dialect;*p++=e->source_old_bundle;
  memcpy(p,e->source_sha256,65);p+=65;memcpy(p,e->span_sha256,65);p+=65;memcpy(p,copy,65);p+=65;
  *p++=e->bytes_available?e->bytes[6]:0;*p++=e->bytes_available?e->bytes[12]:0;
 }
 bool ok=(size_t)(p-tmp)==need;if(ok)memcpy(out,tmp,need);free(tmp);return ok;
}
