/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "actor_name.h"
#include <string.h>
/* ScummVM 38af1883 script_v2.cpp:710-740, script.cpp:1532-1570,
 * resource.cpp:1138-1180. No text rendering or resource-byte copying. */
static bool hash_ok(const char h[65]) {
    if(h[64])return false;
    for(unsigned i=0;i<64;i++)if(!((h[i]>='0'&&h[i]<='9')||(h[i]>='a'&&h[i]<='f')))return false;
    return true;
}
static bool source_ok(const ActorNameSource *s) {
    return s && s->view_id>0 && s->view_id<=(1u<<29)-1 && s->body_size>0 &&
        s->body_size<=65536 && (uint64_t)s->body_offset+s->body_size<=UINT32_MAX &&
        hash_ok(s->resource_sha256) && hash_ok(s->code_sha256);
}
ActorNameStatus actor_name_set(ActorNameEntry *entries,size_t count,int32_t id,unsigned version,
    unsigned dialect,bool translated,const ActorNameSource *source,const uint8_t *bytes,size_t size,
    uint32_t pc,uint32_t start) {
    if(!entries || !source_ok(source) || !bytes || size!=source->body_size || pc>=size || start>=size || version>2)
        return AN_INVALID;
    if(id<0 || (uint32_t)id>=count)return AN_BAD_ACTOR;
    if(dialect!=0 || translated)return AN_UNSUPPORTED;
    size_t pos=start;
    for (;;) {
        if(pos>=size)return AN_TRUNCATED;
        uint8_t c=bytes[pos++];if(!c)break;
        if(c==255) {
            if(pos>=size)return AN_TRUNCATED;
            c=bytes[pos++];
            if(c!=1 && c!=2 && c!=3 && c!=8) {
                if(size-pos<2)return AN_TRUNCATED;
                pos+=2;
            }
        }
    }
    ActorNameEntry next={.present=true,.source=*source,.instruction_pc=pc,.start=start,.size=(uint32_t)(pos-start)};
    ActorNameEntry *old=&entries[id];
    bool same=old->present && old->instruction_pc==pc && old->start==start && old->size==next.size &&
       old->source.view_id==source->view_id && old->source.resource_kind==source->resource_kind &&
       old->source.resource_id==source->resource_id && old->source.body_offset==source->body_offset &&
       old->source.body_size==source->body_size && !strcmp(old->source.resource_sha256,source->resource_sha256) &&
       !strcmp(old->source.code_sha256,source->code_sha256);
    *old=next;return same?AN_UNCHANGED:AN_CHANGED;
}
size_t actor_name_snapshot_size(size_t count) {
    return count>UINT32_MAX || count>(SIZE_MAX-4)/161 ? 0 : 4+count*161;
}
static void put32(uint8_t *p,uint32_t n) { for(unsigned i=0;i<4;i++)p[i]=(uint8_t)(n>>(8*i)); }
bool actor_name_snapshot_encode(const ActorNameEntry *entries,size_t count,uint8_t *out,size_t size) {
    size_t need=actor_name_snapshot_size(count);
    if(!need || !out || (count&&!entries) || size<need)return false;
    for(size_t i=0;i<count;i++)if(entries[i].present &&
       (!source_ok(&entries[i].source) || entries[i].instruction_pc>=entries[i].source.body_size ||
        !entries[i].size || entries[i].start>=entries[i].source.body_size ||
        entries[i].size>entries[i].source.body_size-entries[i].start))return false;
    memset(out,0,need);put32(out,(uint32_t)count);
    for(size_t i=0;i<count;i++) {
        const ActorNameEntry *e=&entries[i];if(!e->present)continue;
        uint8_t *p=out+4+161*i;*p++=1;
        uint32_t fields[]={e->source.view_id,e->source.resource_kind,e->source.resource_id,e->source.body_offset,
            e->source.body_size,e->instruction_pc,e->start,e->size};
        for(unsigned j=0;j<8;j++)put32(p+4*j,fields[j]);
        memcpy(p+32,e->source.resource_sha256,64);memcpy(p+96,e->source.code_sha256,64);
    }
    return true;
}
