/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "actor_costume_decode.h"
#include <string.h>
/* Pinned ScummVM 38af1883 costume.cpp:708-767,1013-1085 (classic old bundle).
 * Safe-profile bounds checks intentionally reject malformed resources. */
static bool hash_ok(const char h[65]) {
    if(h[64])return false;
    for(unsigned i=0;i<64;i++)if(!((h[i]>='0'&&h[i]<='9')||(h[i]>='a'&&h[i]<='f')))return false;
    return true;
}
static bool byte_at(const uint8_t *p,size_t n,size_t i,uint8_t *out) {
    if(i>=n)return false;
    *out=p[i];return true;
}
static bool word_at(const uint8_t *p,size_t n,size_t i,uint16_t *out) {
    if(i>=n||n-i<2)return false;
    *out=(uint16_t)(p[i]|((uint16_t)p[i+1]<<8));return true;
}
ActorCostumeDecodeResult actor_costume_decode(const ActorCostumeDecodeRequest *q,
    const ActorCostumeData *before,const uint8_t *data,size_t size,ActorCostumeHashVerifier verify) {
    ActorCostumeDecodeResult r={.status=ACD_INVALID};
    if(!q||!before)return r;
    r.request=*q;r.before=*before;r.after=*before;ActorCostumeData staged=*before;
    if(q->version<1||q->version>2||!q->old_bundle_no_new_costumes||q->source.kind!=3||!q->source.source_id||
       q->source.source_id>(1u<<29)-1||!hash_ok(q->source.code_sha256)||
       !hash_ok(q->source.catalog_sha256)||!hash_ok(q->resource_sha256)||!q->costume_id||
       q->facing>=360||!verify)return r;
    /* Source uses signed int for frame*4+direction; do not invent wrap. */
    if(q->frame>(INT32_MAX-3u)/4u){r.status=ACD_CAPACITY;return r;}
    if(!data||!size){r.status=ACD_MISSING_RESOURCE;return r;}
    if(!verify(data,size,q->resource_sha256)){r.status=ACD_HASH_MISMATCH;return r;}
    r.status=ACD_MALFORMED;
    uint16_t declared;if(size>UINT16_MAX||!word_at(data,size,0,&declared)||declared!=size)return r;
    uint8_t n,format;if(!byte_at(data,size,4,&n)||!byte_at(data,size,5,&format))return r;
    format&=0x7f;if(format!=0x57&&format!=0x58&&format!=0x59)return r;
    size_t ptr=6+(format==0x57?0:1),base=format==0x57?4:0;
    size_t offsets=ptr+(format==0x57?18:34);uint16_t cmd_offset;
    if(!word_at(data,size,ptr,&cmd_offset))return r;
    size_t commands=base+cmd_offset;
    unsigned facing=q->facing>=71&&q->facing<=109?1:q->facing>=109&&q->facing<=251?2:
                    q->facing>=251&&q->facing<=289?0:3;
    uint32_t animation=q->frame*4+facing;r.animation=animation;
    if(animation>n){r.status=ACD_NO_ANIMATION;return r;}
    uint16_t offset;if(!word_at(data,size,offsets+2*animation,&offset))return r;
    if(!offset){r.status=ACD_NO_ANIMATION;return r;}
    size_t pos=base+offset;uint16_t mask;
    if(q->version==1){uint8_t m;if(!byte_at(data,size,pos++,&m))return r;mask=(uint16_t)m<<8;}
    else {if(!word_at(data,size,pos,&mask))return r;pos+=2;}
    r.channel_mask=mask;
    for(unsigned i=0;i<16;i++)if(mask&(0x8000u>>i)) {
        uint8_t raw;if(!byte_at(data,size,pos++,&raw))return r;
        bool selected=(q->usemask&(0x8000u>>i))!=0;
        if(!selected) {
            if(raw!=255){uint8_t ignored;if(!byte_at(data,size,pos++,&ignored))return r;}
            continue;
        }
        if(raw==255){staged.current[i]=UINT16_MAX;staged.start[i]=0;staged.frame[i]=(uint16_t)animation;continue;}
        uint8_t extra,cmd;if(!byte_at(data,size,pos++,&extra)||!byte_at(data,size,commands+raw,&cmd))return r;
        if(cmd==0x7a)staged.stopped&=(uint16_t)~(1u<<i);
        else if(cmd==0x79)staged.stopped|=(uint16_t)(1u<<i);
        else {
            uint16_t end=(uint16_t)(raw+(extra&127));
            if(commands+end>=size)return r;
            staged.current[i]=(uint16_t)(raw|((extra&128)?0x8000:0));
            staged.start[i]=raw;staged.end[i]=end;staged.frame[i]=(uint16_t)animation;
        }
    }
    r.after=staged;r.status=ACD_OK;return r;
}
static bool same_data(const ActorCostumeData *a,const ActorCostumeData *b) {
    return a->needs_init==b->needs_init && a->anim_counter==b->anim_counter &&
       a->sound_counter==b->sound_counter && a->sound_pos==b->sound_pos && a->stopped==b->stopped &&
       !memcmp(a->anim_type,b->anim_type,sizeof a->anim_type) &&
       !memcmp(a->current,b->current,sizeof a->current) && !memcmp(a->start,b->start,sizeof a->start) &&
       !memcmp(a->end,b->end,sizeof a->end) && !memcmp(a->frame,b->frame,sizeof a->frame);
}
static bool same_request(const ActorCostumeDecodeRequest *a,const ActorCostumeDecodeRequest *b) {
    const ActorLogicSource *x=&a->source,*y=&b->source;
    if(!hash_ok(x->code_sha256)||!hash_ok(y->code_sha256)||!hash_ok(x->catalog_sha256)||
       !hash_ok(y->catalog_sha256)||!hash_ok(a->resource_sha256)||!hash_ok(b->resource_sha256))return false;
    return x->kind==y->kind && x->source_id==y->source_id && x->pc==y->pc && x->slot==y->slot &&
       x->slot_generation==y->slot_generation && !strcmp(x->code_sha256,y->code_sha256) &&
       !strcmp(x->catalog_sha256,y->catalog_sha256) && a->reset_epoch==b->reset_epoch &&
       a->actor_generation==b->actor_generation && a->resource_generation==b->resource_generation &&
       a->actor_id==b->actor_id && a->costume_id==b->costume_id && a->facing==b->facing &&
       a->version==b->version && a->frame==b->frame && a->usemask==b->usemask &&
       a->old_bundle_no_new_costumes==b->old_bundle_no_new_costumes &&
       !strcmp(a->resource_sha256,b->resource_sha256);
}
bool actor_costume_decode_commit(const ActorCostumeDecodeResult *r,const ActorCostumeDecodeRequest *q,
    ActorLogicState *s,ActorCostumeData *data,size_t count,const uint8_t *resource,size_t size,
    ActorCostumeHashVerifier verify) {
    if(!r||!q||!s||!s->actors||!data||!resource||!verify||
       (r->status!=ACD_OK&&r->status!=ACD_NO_ANIMATION)||!same_request(&r->request,q)||
       q->actor_id>=s->actor_count||count!=s->actor_count||s->reset_epoch!=q->reset_epoch||
       s->actors[q->actor_id].generation!=q->actor_generation||s->actors[q->actor_id].costume!=q->costume_id||
       s->actors[q->actor_id].facing!=q->facing||!same_data(&data[q->actor_id],&r->before)||
       !verify(resource,size,q->resource_sha256))return false;
    /* Recompute from the admitted bytes; even an internally tampered staged
     * result cannot be used as a generic state acknowledgement. */
    ActorCostumeDecodeResult computed=actor_costume_decode(q,&data[q->actor_id],resource,size,verify);
    if(computed.status!=r->status||computed.animation!=r->animation||computed.channel_mask!=r->channel_mask||
       !same_data(&computed.after,&r->after))return false;
    data[q->actor_id]=computed.after;return true;
}
