/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "object_context.h"
#include "transaction.h"
#include <limits.h>
#include <stdlib.h>
#include <string.h>

static bool sha_hex(const char s[65]) {
    if (!s || s[64]) return false;
    for (unsigned i=0;i<64;i++)
        if (!((s[i]>='0'&&s[i]<='9')||(s[i]>='a'&&s[i]<='f'))) return false;
    return true;
}
static void sha_to_hex(const uint8_t in[32],char out[65]) {
    static const char x[]="0123456789abcdef";
    for (unsigned i=0;i<32;i++) { out[2*i]=x[in[i]>>4]; out[2*i+1]=x[in[i]&15]; }
    out[64]=0;
}
static void le(uint8_t **p,uint64_t v,unsigned n) {
    for (unsigned i=0;i<n;i++) { *(*p)++=(uint8_t)v; v>>=8; }
}
static const FullResourceEntry *find_resource(const FullResourceCatalog *c,
                                                const ObjectContextSourceSpan *s) {
    if (!c || !s) return NULL;
    for (size_t i=0;i<c->entry_count;i++) {
        const FullResourceEntry *e=&c->entries[i];
        if (e->kind==s->resource_kind && e->id==s->resource_id &&
            e->identity.view_id==s->view_id && e->identity.generation==s->generation)
            return e;
    }
    return NULL;
}
static bool span_zero(const ObjectContextSourceSpan *s) {
    return s&&s->resource_kind==0&&s->resource_id==0&&s->view_id==0&&s->generation==0&&
        s->source_local_slot==0&&s->reserved==0&&s->version==0&&s->dialect==0&&s->old_bundle==0&&s->offset==0&&s->size==0&&
        s->resource_sha256[0]==0&&s->span_sha256[0]==0;
}
static void entry_clear(ObjectContextEntry *e) {
    if (e) { free(e->initial_bytes); if(e->bytes_owner)free(e->bytes); memset(e,0,sizeof *e); }
}
static ObjectContextStatus span_admit(const ObjectContextSourceSpan *s,const FullResourceCatalog *catalog,
                       FullResourceVerifyBytes verify,void *opaque,
                       ObjectContextEntry *out,size_t *total,
                       const ObjectContextRowSpec *row,
                       ObjectContextVerifyOBCDSpan verify_object_span,void *span_opaque,
                       uint8_t version,uint8_t dialect,uint8_t old_bundle) {
    const FullResourceEntry *resource=find_resource(catalog,s);
    char identity[65];
    if(s->resource_kind!=FULL_RESOURCE_ROOM||s->resource_id<0||!s->view_id||
       s->version!=version||s->dialect!=dialect||s->old_bundle!=old_bundle||s->reserved)return OBJECT_CONTEXT_INVALID;
    if(!resource){
        if(s->resource_kind<5&&(!catalog->bounds_known[s->resource_kind]||!catalog->entries_complete[s->resource_kind]))
            return OBJECT_CONTEXT_NEEDS_CONTEXT;
        return OBJECT_CONTEXT_PROVENANCE;
    }
    if(resource->backing!=FULL_RESOURCE_BACKING_AVAILABLE||!resource->bytes||resource->size==0)
        return OBJECT_CONTEXT_NEEDS_CONTEXT;
    if(!sha_hex(s->resource_sha256)||!sha_hex(s->span_sha256))return OBJECT_CONTEXT_INVALID;
    if(s->size<13||s->size>OBJECT_CONTEXT_MAX_OBCD_BYTES||s->offset>resource->size||s->size>resource->size-s->offset)
        return OBJECT_CONTEXT_INVALID;
    sha_to_hex(resource->identity.sha256,identity);
    if(memcmp(s->resource_sha256,identity,65)||
       !verify(resource->bytes,resource->size,s->resource_sha256,opaque)||
       !verify(resource->bytes+s->offset,s->size,s->span_sha256,opaque)||
       !verify_object_span||!verify_object_span(row,resource,span_opaque))return OBJECT_CONTEXT_PROVENANCE;
    if(*total>OBJECT_CONTEXT_MAX_TOTAL_BYTES-s->size)return OBJECT_CONTEXT_CAPACITY;
    out->source_kind=s->resource_kind;out->source_id=s->resource_id;
    out->source_view_id=s->view_id;out->source_generation=s->generation;
    out->source_size=s->size;out->source_offset=s->offset;out->source_local_slot=s->source_local_slot;
    out->source_version=s->version;out->source_dialect=s->dialect;out->source_old_bundle=s->old_bundle;
    memcpy(out->source_sha256,s->resource_sha256,65);memcpy(out->span_sha256,s->span_sha256,65);
    out->initial_bytes=malloc(s->size);out->bytes=malloc(s->size);
    out->bytes_owner=out->bytes!=NULL;
    if (!out->initial_bytes||!out->bytes) return OBJECT_CONTEXT_CAPACITY;
    memcpy(out->initial_bytes,resource->bytes+s->offset,s->size);
    memcpy(out->bytes,resource->bytes+s->offset,s->size);
    out->bytes_available=1;out->object.obcd_known=true;
    out->object.class_bits=out->bytes[6];out->object.preposition_byte=out->bytes[12];
    *total+=s->size;return OBJECT_CONTEXT_OK;
}
ObjectContextStatus object_context_admit(const ObjectContextSpec *s,
    const FullResourceRuntime *resource_runtime,FullResourceVerifyBytes verify,void *opaque,
    ObjectContextVerifyOBCDSpan verify_object_span,void *span_opaque,ObjectContextRuntime **out) {
    if (!s||!resource_runtime||!resource_runtime->initialized||!verify||!out||*out ||
        !verify_object_span||
        (s->version>2) || s->dialect>FULL_RESOURCE_C64 || s->old_bundle>1 ||
        s->global_object_count<0 || s->global_object_count>65536 ||
        (s->version==0&&s->global_object_count>256) ||
        s->row_count>OBJECT_CONTEXT_MAX_ROWS || s->inventory_capacity>OBJECT_CONTEXT_MAX_ROWS ||
        s->inventory_count>s->inventory_capacity ||
        s->local_complete>1 || s->inventory_complete>1 ||
        (!s->row_count&&s->rows) || (s->row_count&&!s->rows) ||
        (s->inventory_capacity&&!s->inventory_ids) ||
        !sha_hex(s->catalog_sha256) || !sha_hex(s->expected_catalog_sha256) ||
        memcmp(s->catalog_sha256,s->expected_catalog_sha256,65) ||
        resource_runtime->version!=s->version || resource_runtime->dialect!=s->dialect ||
        resource_runtime->reset_epoch!=s->initial_epoch ||
        memcmp(resource_runtime->catalog_sha256,s->catalog_sha256,65)) return OBJECT_CONTEXT_INVALID;
    const FullResourceCatalog *resources=&resource_runtime->catalog;
    uint32_t local_count=0,inventory_rows=0,occupied=0;size_t total=0;
    for(uint32_t i=0;i<s->inventory_capacity;i++)if(s->inventory_ids&&s->inventory_ids[i])occupied++;
    if(occupied!=s->inventory_count)return OBJECT_CONTEXT_INVALID;
    for(uint32_t i=0;i<s->row_count;i++) {
        if(s->rows[i].copy_kind==OBJECT_CONTEXT_LOCAL)local_count++;
        else if(s->rows[i].copy_kind==OBJECT_CONTEXT_INVENTORY)inventory_rows++;
        else return OBJECT_CONTEXT_INVALID;
    }
    if(inventory_rows>s->inventory_capacity||local_count>s->row_count||
       local_count+s->inventory_capacity<s->row_count)return OBJECT_CONTEXT_INVALID;
    if(local_count>OBJECT_CONTEXT_MAX_ROWS-s->inventory_capacity)return OBJECT_CONTEXT_CAPACITY;
    ObjectContextRuntime *r=calloc(1,sizeof *r);if(!r)return OBJECT_CONTEXT_CAPACITY;
    r->row_capacity=local_count+s->inventory_capacity;
    r->rows=calloc(r->row_capacity?r->row_capacity:1,sizeof *r->rows);
    r->oi_objects=calloc(r->row_capacity?r->row_capacity:1,sizeof *r->oi_objects);
    r->table_rows=calloc(s->global_object_count?s->global_object_count:1,sizeof *r->table_rows);
    r->inventory_ids=calloc(s->inventory_capacity?s->inventory_capacity:1,sizeof *r->inventory_ids);
    r->initial_inventory_ids=calloc(s->inventory_capacity?s->inventory_capacity:1,sizeof *r->initial_inventory_ids);
    if(!r->rows||!r->oi_objects||!r->table_rows||!r->inventory_ids||!r->initial_inventory_ids)goto capacity;
    r->version=s->version;r->dialect=s->dialect;r->old_bundle=s->old_bundle;r->epoch=s->initial_epoch;r->mutation_generation=0;
    r->global_object_count=s->global_object_count;r->row_count=s->row_count;
    r->inventory_capacity=s->inventory_capacity;r->inventory_count=s->inventory_count;r->initial_inventory_count=s->inventory_count;
    r->local_complete=s->local_complete;r->inventory_complete=s->inventory_complete;
    r->table_capacity=(size_t)s->global_object_count;r->initial_row_count=s->row_count;
    memcpy(r->catalog_sha256,s->catalog_sha256,65);
    if(s->inventory_capacity){
        for(uint32_t i=0;i<s->inventory_capacity;i++){
            int32_t id=s->inventory_ids[i];if(id<0||id>65535)goto invalid;
            r->inventory_ids[i]=r->initial_inventory_ids[i]=id;
        }
    }
    uint8_t last_kind=0;uint16_t last_slot=0;bool have_last=false;
    for(uint32_t i=0;i<s->row_count;i++){
        const ObjectContextRowSpec *row=&s->rows[i];ObjectContextEntry *e=&r->rows[i];
        if(row->copy_kind>OBJECT_CONTEXT_INVENTORY||row->object_kind>OI_ACTOR||row->source.reserved!=0||
           (s->version>0&&(row->object_kind!=OI_FOREGROUND||row->object_id==0))||row->object_id<0||row->object_id>65535||
           (row->copy_kind==OBJECT_CONTEXT_INVENTORY&&row->object_id==0)||
           (s->version==0&&row->object_id>255)||row->present>1||row->floating>1||row->bytes_available>1)goto invalid;
        if(!row->present||(row->copy_kind==OBJECT_CONTEXT_INVENTORY&&row->floating))goto invalid;
        if(have_last&&(row->copy_kind<last_kind||(row->copy_kind==last_kind&&row->slot<=last_slot)))goto invalid;
        have_last=true;last_kind=row->copy_kind;last_slot=row->slot;
        if(row->copy_kind==OBJECT_CONTEXT_INVENTORY &&
           (row->slot>=s->inventory_capacity||r->inventory_ids[row->slot]!=row->object_id))goto invalid;
        e->copy_kind=row->copy_kind;e->initial_row=1;e->object=(OIObject){
            .id=row->object_id,.local_slot=row->slot,.kind=(OIKind)row->object_kind,
            .local_present=row->copy_kind==OBJECT_CONTEXT_LOCAL&&row->present,
            .floating=row->copy_kind==OBJECT_CONTEXT_LOCAL&&row->floating,
            .inventory_copy=row->copy_kind==OBJECT_CONTEXT_INVENTORY,
            .obcd_known=false,.inventory_slot=row->slot};
        e->initial_object=e->object;
        if(row->bytes_available){
            ObjectContextStatus span_status=span_admit(&row->source,resources,verify,opaque,e,&total,row,verify_object_span,span_opaque,s->version,s->dialect,s->old_bundle);
            if(span_status!=OBJECT_CONTEXT_OK){object_context_free(r);return span_status;}
            if(row->copy_kind==OBJECT_CONTEXT_LOCAL){
                for(uint32_t prior=0;prior<i;prior++){
                    ObjectContextEntry *p=&r->rows[prior];
                    if(p->copy_kind!=OBJECT_CONTEXT_LOCAL||!p->bytes_available||
                       p->source_kind!=e->source_kind||p->source_id!=e->source_id||
                       p->source_view_id!=e->source_view_id||p->source_generation!=e->source_generation)
                        continue;
                    uint64_t p_end=(uint64_t)p->source_offset+p->source_size;
                    uint64_t e_end=(uint64_t)e->source_offset+e->source_size;
                    if(e->source_offset>=p_end||p->source_offset>=e_end)continue;
                    if(p->source_offset!=e->source_offset||p->source_size!=e->source_size){
                        object_context_free(r);return OBJECT_CONTEXT_INVALID;
                    }
                    free(e->bytes);e->bytes=p->bytes;e->bytes_owner=0;break;
                }
            }
        }else if(!span_zero(&row->source))goto invalid;
        e->initial_object=e->object;
    }
    if(inventory_rows!=s->inventory_count)goto invalid;
    *out=r;return OBJECT_CONTEXT_OK;
invalid: object_context_free(r);return OBJECT_CONTEXT_INVALID;
capacity: object_context_free(r);return OBJECT_CONTEXT_CAPACITY;
}
void object_context_free(ObjectContextRuntime *r) {
    if(!r)return;
    for(uint32_t i=0;i<r->row_count;i++)entry_clear(&r->rows[i]);
    free(r->rows);free(r->oi_objects);free(r->table_rows);free(r->inventory_ids);free(r->initial_inventory_ids);free(r);
}
ObjectContextStatus object_context_bind(ObjectContextRuntime *r,const ObjectContextBindings *b,OIContext *out) {
    if(!r||!b||!out||r->epoch==UINT64_MAX||b->table_count!=r->table_capacity||
       b->owner_known>1||b->state_known>1||b->object_table_known>1||b->local_table_known>1||
       b->ego_owner_known>1||b->command_object_known>1||
       (r->table_capacity&&(!b->owner||!b->state)))return OBJECT_CONTEXT_INVALID;
    for(uint32_t i=0;i<r->row_count;i++){
        r->oi_objects[i]=r->rows[i].object;
        ObjectContextEntry *e=&r->rows[i];
        if(e->bytes_available){r->oi_objects[i].obcd_known=true;r->oi_objects[i].class_bits=e->bytes[6];r->oi_objects[i].preposition_byte=e->bytes[12];}
        else r->oi_objects[i].obcd_known=false;
    }
    for(size_t i=0;i<r->table_capacity;i++)r->table_rows[i]=(OITableEntry){
        .id=(int32_t)i,.present=true,.owner_known=b->owner_known,.state_known=b->state_known,
        .owner=b->owner?b->owner[i]:0,.state=b->state?b->state[i]:0};
    *out=(OIContext){.version=r->version,.local_objects=r->oi_objects,.local_object_count=r->row_count,
        .object_table=r->table_rows,.object_table_count=r->table_capacity,.global_object_count=r->global_object_count,
        .object_table_known=b->object_table_known,.local_table_known=b->local_table_known&&r->local_complete,
        .inventory_known=r->inventory_complete,.inventory_ids=r->inventory_ids,.inventory_slots=r->inventory_capacity,
        .inventory_count=(uint16_t)r->inventory_count,.inventory_capacity=(uint16_t)r->inventory_capacity,
        .ego_owner_known=b->ego_owner_known,.ego_owner=b->ego_owner,
        .command_object=b->command_object};
    return OBJECT_CONTEXT_OK;
}
ObjectContextStatus object_context_reset(ObjectContextRuntime *r,uint64_t expected,uint64_t next,
    uint8_t *owner,uint8_t *state,const uint8_t *initial_owner,const uint8_t *initial_state,size_t table_count) {
    if(!r||r->epoch!=expected)return OBJECT_CONTEXT_STALE;
    if(next<=expected||expected==UINT64_MAX||table_count!=r->table_capacity||
       (table_count&&(!owner||!state||!initial_owner||!initial_state)))return OBJECT_CONTEXT_INVALID;
    uint32_t kept=0;
    for(uint32_t i=0;i<r->row_count;i++){
        ObjectContextEntry *e=&r->rows[i];
        if(!e->initial_row){entry_clear(e);continue;}
        if(kept!=i){r->rows[kept]=*e;memset(e,0,sizeof *e);}
        e=&r->rows[kept++];e->object=e->initial_object;
        if(e->bytes_available)memcpy(e->bytes,e->initial_bytes,e->source_size);
    }
    r->row_count=kept;r->inventory_count=r->initial_inventory_count;
    if(r->inventory_capacity)memcpy(r->inventory_ids,r->initial_inventory_ids,r->inventory_capacity*sizeof *r->inventory_ids);
    if(table_count){memcpy(owner,initial_owner,table_count);memcpy(state,initial_state,table_count);}
    r->epoch=next;r->mutation_generation=0;return OBJECT_CONTEXT_OK;
}
bool object_context_snapshot_digest(const ObjectContextRuntime *r,
    const uint8_t *owner,const uint8_t *state,size_t table_count,
    FullResourceDigestBytes digest,void *digest_opaque,char out[OBJECT_CONTEXT_SHA256_HEX]) {
    if(!r||!digest||!out||table_count!=r->table_capacity||
       (table_count&&(!owner||!state))||!sha_hex(r->catalog_sha256))return false;
    const size_t row_size=243,header_size=107;
    if(table_count>(SIZE_MAX-header_size)/2 || r->inventory_capacity>(SIZE_MAX-header_size-table_count*2)/4 ||
       r->row_count>(SIZE_MAX-header_size-table_count*2-r->inventory_capacity*4)/row_size)return false;
    size_t size=header_size+table_count*2+(size_t)r->inventory_capacity*4+(size_t)r->row_count*row_size;
    uint8_t *data=malloc(size?size:1);if(!data)return false;uint8_t *p=data;
    memcpy(p,"OCTX",4);p+=4;*p++=2;*p++=r->version;*p++=r->dialect;*p++=r->old_bundle;
    *p++=r->local_complete;*p++=r->inventory_complete;
    le(&p,r->epoch,8);le(&p,r->mutation_generation,8);le(&p,(uint32_t)r->global_object_count,4);
    le(&p,r->inventory_capacity,4);le(&p,r->inventory_count,4);le(&p,r->row_count,4);
    memcpy(p,r->catalog_sha256,65);p+=65;
    for(size_t i=0;i<table_count;i++){*p++=owner[i];*p++=state[i];}
    for(uint32_t i=0;i<r->inventory_capacity;i++)le(&p,(uint32_t)r->inventory_ids[i],4);
    for(uint32_t i=0;i<r->row_count;i++){
        const ObjectContextEntry *e=&r->rows[i];char copy_sha[65]={0};
        if(e->bytes_available){if(!digest(e->bytes,e->source_size,copy_sha,digest_opaque)||!sha_hex(copy_sha)){free(data);return false;}}
        *p++=e->copy_kind;le(&p,(uint32_t)e->object.id,4);*p++=(uint8_t)e->object.kind;
        le(&p,e->object.local_slot,2);*p++=e->object.local_present;*p++=e->object.floating;
        *p++=e->bytes_available;le(&p,e->source_kind,4);le(&p,(uint32_t)e->source_id,4);
        le(&p,e->source_view_id,8);le(&p,e->source_generation,8);le(&p,e->source_offset,4);le(&p,e->source_size,4);le(&p,e->source_local_slot,2);
        *p++=e->source_version;*p++=e->source_dialect;*p++=e->source_old_bundle;
        memcpy(p,e->source_sha256,65);p+=65;memcpy(p,e->span_sha256,65);p+=65;memcpy(p,copy_sha,65);p+=65;
    }
    bool ok=(size_t)(p-data)==size&&digest(data,size,out,digest_opaque)&&sha_hex(out);
    free(data);return ok;
}
static ObjectContextEntry *find_entry(ObjectContextRuntime *r,int32_t id,OIKind kind,uint8_t copy,uint16_t slot) {
    int32_t lookup_id=r->version==0?(id&0xff):id;
    for(uint32_t i=0;i<r->row_count;i++) {
        ObjectContextEntry *e=&r->rows[i];
        if(e->copy_kind==copy&&e->object.id==lookup_id&&e->object.kind==kind&&e->object.local_slot==slot)return e;
    }
    return NULL;
}
static ObjectContextEntry *find_preposition(ObjectContextRuntime *r,const OIResult *o,int32_t id,OIKind kind) {
    if(o->location==OI_ROOM||o->location==OI_FLOATING)
        return find_entry(r,id,kind,OBJECT_CONTEXT_LOCAL,o->local_slot);
    if(o->location==OI_INVENTORY)for(uint32_t i=0;i<r->inventory_capacity;i++)if(r->inventory_ids[i]==id)
        return find_entry(r,id,kind,OBJECT_CONTEXT_INVENTORY,(uint16_t)i);
    return NULL;
}
static bool stage_change(ObjectContextStage *s,uint16_t domain,uint16_t field,int32_t subject,
                         uint8_t copy,uint16_t slot,uint64_t before,uint64_t after,
                         const ObjectContextCallsite *call,const ObjectContextEntry *source) {
    if(s->change_count>=OBJECT_CONTEXT_MAX_ROWS*2u)return false;
    if(s->change_count==s->change_capacity){
        uint32_t capacity=s->change_capacity?s->change_capacity*2u:8u;
        if(capacity>OBJECT_CONTEXT_MAX_ROWS*2u)capacity=OBJECT_CONTEXT_MAX_ROWS*2u;
        ObjectContextChange *next=realloc(s->changes,(size_t)capacity*sizeof *next);
        if(!next)return false;s->changes=next;s->change_capacity=capacity;
    }
    ObjectContextChange *c=&s->changes[s->change_count++];memset(c,0,sizeof *c);
    c->domain=domain;c->field=field;c->subject=subject;c->copy_kind=copy;c->slot=slot;c->before=before;c->after=after;
    if(source){c->source_kind=source->source_kind;c->source_local_slot=source->source_local_slot;
        c->source_version=source->source_version;c->source_dialect=source->source_dialect;c->source_old_bundle=source->source_old_bundle;
        c->source_id=source->source_id;c->source_view_id=source->source_view_id;
        c->source_generation=source->source_generation;c->source_offset=source->source_offset;
        c->source_size=source->source_size;memcpy(c->source_sha256,source->source_sha256,65);}
    else {c->source_kind=UINT32_MAX;c->source_id=(int32_t)call->view_id;c->source_view_id=call->view_id;
        c->source_version=call->version;c->source_dialect=call->dialect;c->source_old_bundle=call->old_bundle;
        c->source_generation=call->slot_generation;memcpy(c->source_sha256,call->code_sha256,65);}
    return true;
}
static void requested_hooks(ObjectContextStage *s) {
    if(s->result.stop_object_script)s->required_hooks|=OBJECT_CONTEXT_HOOK_STOP_OBJECT_SCRIPT;
    if(s->result.dirty_object_rect)s->required_hooks|=OBJECT_CONTEXT_HOOK_DIRTY_OBJECT_RECT;
    if(s->result.clear_draw_queue)s->required_hooks|=OBJECT_CONTEXT_HOOK_CLEAR_DRAW_QUEUE;
    if(s->result.redraw_inventory)s->required_hooks|=OBJECT_CONTEXT_HOOK_REDRAW_INVENTORY;
    if(s->result.nuke_floating_object)s->required_hooks|=OBJECT_CONTEXT_HOOK_NUKE_FLOATING;
}
ObjectContextStatus object_context_stage(ObjectContextRuntime *r,const ObjectContextCallsite *c,
    const ObjectContextBindings *b,ObjectContextValidateCallsite validate,void *opaque,ObjectContextStage *out) {
    if(!r||!c||!b||!validate||!out||!sha_hex(c->code_sha256)||!sha_hex(c->catalog_sha256)||
       c->version!=r->version||c->dialect!=r->dialect||c->old_bundle!=r->old_bundle||c->object_epoch!=r->epoch||
       memcmp(c->catalog_sha256,r->catalog_sha256,65)||c->pc>=c->next_pc||!validate(c,opaque))return OBJECT_CONTEXT_INVALID;
    memset(out,0,sizeof *out);out->callsite=*c;out->epoch=r->epoch;
    out->mutation_generation=r->mutation_generation;
    OIContext ctx;ObjectContextStatus cs=object_context_bind(r,b,&ctx);
    if(cs!=OBJECT_CONTEXT_OK){out->status=cs;return cs;}
    bool v0_command=(r->version==0&&c->resolved_id==0&&
        (c->operation==OI_GET_OWNER||c->operation==OI_SET_OWNER||c->operation==OI_PICKUP));
    if(v0_command&&!b->command_object_known){out->status=OBJECT_CONTEXT_NEEDS_CONTEXT;out->result.status=OI_NEEDS_CONTEXT;out->result.needs=OI_NEED_COMMAND_OBJECT;return out->status;}
    OIRequest q={.operation=(OIOperation)c->operation,.resolved_id=c->resolved_id,
        .secondary=c->resolved_secondary,.nes_platform=c->dialect==FULL_RESOURCE_NES};
    OIStatus os=oi_execute(&ctx,&q,&out->result);
    if(os==OI_INVALID){out->status=OBJECT_CONTEXT_INVALID;return out->status;}
    if(os==OI_MISSING||os==OI_NEEDS_CONTEXT){out->status=OBJECT_CONTEXT_NEEDS_CONTEXT;return out->status;}
    if(os==OI_CAPACITY){out->status=OBJECT_CONTEXT_CAPACITY;return out->status;}
    if(os!=OI_OK&&os!=OI_UNCHANGED){out->status=OBJECT_CONTEXT_INVALID;return out->status;}
    requested_hooks(out);
    if(out->result.has_owner_delta&&!stage_change(out,SCUMM_CHANGE_OBJECT,SCUMM_OBJECT_OWNER,out->result.object_id,
        0,0,out->result.owner_before,out->result.owner_after,c,NULL)){out->status=OBJECT_CONTEXT_CAPACITY;return out->status;}
    if(out->result.has_state_delta&&!stage_change(out,SCUMM_CHANGE_OBJECT,SCUMM_OBJECT_STATE,out->result.object_id,
        0,0,out->result.state_before,out->result.state_after,c,NULL)){out->status=OBJECT_CONTEXT_CAPACITY;return out->status;}
    if(out->result.has_preposition_delta){
        OIKind kind=r->version==0?(OIKind)(out->result.object_id>>8):OI_FOREGROUND;
        ObjectContextEntry *e=find_preposition(r,&out->result,out->result.object_id,kind);
        if(!e||!e->bytes_available||e->bytes[12]!=out->result.preposition_before){out->status=OBJECT_CONTEXT_STALE;return out->status;}
        uint16_t target_slot=e->copy_kind==OBJECT_CONTEXT_INVENTORY?e->object.inventory_slot:e->object.local_slot;
        if(!stage_change(out,SCUMM_CHANGE_OBJECT,OBJECT_CONTEXT_SCENE_PREPOSITION,out->result.object_id,
            e->copy_kind,target_slot,out->result.preposition_before,out->result.preposition_after,c,e)){
            out->status=OBJECT_CONTEXT_CAPACITY;return out->status;}
    }
    if(out->result.remove_inventory_entry) {
        for(uint32_t slot=0;slot<r->inventory_capacity;slot++) {
            if(r->inventory_ids[slot]!=out->result.object_id)continue;
            if(!stage_change(out,SCUMM_CHANGE_OBJECT,OBJECT_CONTEXT_INVENTORY_ID,out->result.object_id,
                OBJECT_CONTEXT_INVENTORY,(uint16_t)slot,out->result.object_id,0,c,NULL)){out->status=OBJECT_CONTEXT_CAPACITY;return out->status;}
            break;
        }
    }
    if(out->result.nuke_floating_object){
        OIKind kind=r->version==0?(OIKind)(out->result.object_id>>8):OI_FOREGROUND;
        for(uint32_t i=0;i<r->row_count;i++){
            ObjectContextEntry *e=&r->rows[i];
            if(e->copy_kind==OBJECT_CONTEXT_LOCAL&&e->object.id==out->result.object_id&&e->object.kind==kind&&
               e->object.local_present&&e->object.floating)
                if(!stage_change(out,SCUMM_CHANGE_OBJECT,OBJECT_CONTEXT_LOCAL_PRESENT,out->result.object_id,
                    e->copy_kind,e->object.local_slot,1,0,c,e)){out->status=OBJECT_CONTEXT_CAPACITY;return out->status;}
        }
    }
    if(out->result.insert_inventory_entry){
        OIKind kind=r->version==0?(OIKind)(out->result.object_id>>8):OI_FOREGROUND;
        ObjectContextEntry *e=find_entry(r,out->result.object_id,kind,OBJECT_CONTEXT_LOCAL,out->result.local_slot);
        uint16_t slot=out->result.inventory_slot;
        if(!e||!e->bytes_available||slot>=r->inventory_capacity||r->inventory_ids[slot]!=0){out->status=OBJECT_CONTEXT_NEEDS_CONTEXT;return out->status;}
        out->inventory_copy=malloc(e->source_size);if(!out->inventory_copy){out->status=OBJECT_CONTEXT_CAPACITY;return out->status;}
        memcpy(out->inventory_copy,e->bytes,e->source_size);out->inventory_copy_size=e->source_size;
        out->inventory_copy_slot=slot;out->inventory_copy_object=out->result.object_id;
        if(!stage_change(out,SCUMM_CHANGE_OBJECT,OBJECT_CONTEXT_INVENTORY_ID,out->result.object_id,
            OBJECT_CONTEXT_INVENTORY,slot,0,out->result.object_id,c,e)||
           !stage_change(out,SCUMM_CHANGE_RESOURCE,OBJECT_CONTEXT_OBCD_COPY_SHA256,out->result.object_id,
            OBJECT_CONTEXT_INVENTORY,slot,0,e->source_size,c,e)){out->status=OBJECT_CONTEXT_CAPACITY;return out->status;}
    }
    out->no_pending_hooks=out->required_hooks==0;
    out->status=out->required_hooks?OBJECT_CONTEXT_HOOKS_PENDING:OBJECT_CONTEXT_OK;
    return out->status;
}
void object_context_stage_clear(ObjectContextStage *s) {
    if(s){free(s->inventory_copy);free(s->changes);memset(s,0,sizeof *s);}
}
ObjectContextStatus object_context_apply_preposition(ObjectContextRuntime *r,const ObjectContextStage *s,
    ObjectContextValidateCallsite validate,void *validate_opaque) {
    if(!r||!s||!s->changes||s->status!=OBJECT_CONTEXT_OK||!s->no_pending_hooks||s->required_hooks||
       s->epoch!=r->epoch||s->callsite.object_epoch!=r->epoch||
       s->mutation_generation!=r->mutation_generation||r->mutation_generation==UINT64_MAX||
       !validate||!validate(&s->callsite,validate_opaque)||
       s->callsite.operation!=OI_SET_PREPOSITION||!s->result.has_preposition_delta||s->change_count!=1)
        return OBJECT_CONTEXT_INVALID;
    const ObjectContextChange *c=&s->changes[0];
    if(c->field!=OBJECT_CONTEXT_SCENE_PREPOSITION||c->domain!=SCUMM_CHANGE_OBJECT)
        return OBJECT_CONTEXT_INVALID;
    uint8_t expected=(uint8_t)((s->result.preposition_before&0x1f)|
        ((uint8_t)s->callsite.resolved_secondary<<5));
    if(c->subject!=s->callsite.resolved_id||s->result.object_id!=s->callsite.resolved_id||
       c->before!=s->result.preposition_before||c->after!=expected||
       s->result.preposition_after!=expected)return OBJECT_CONTEXT_INVALID;
    ObjectContextEntry *e=find_entry(r,c->subject,(OIKind)(r->version==0?(c->subject>>8):OI_FOREGROUND),
                                     c->copy_kind,c->slot);
    if(!e||!e->bytes_available||e->source_kind!=c->source_kind||e->source_local_slot!=c->source_local_slot||
       e->source_version!=c->source_version||e->source_dialect!=c->source_dialect||e->source_old_bundle!=c->source_old_bundle||e->source_id!=c->source_id||
       e->source_view_id!=c->source_view_id||e->source_generation!=c->source_generation||
       e->source_offset!=c->source_offset||e->source_size!=c->source_size||
       memcmp(e->source_sha256,c->source_sha256,65)||e->bytes[12]!=c->before||
       e->bytes[12]!=s->result.preposition_before||c->after!=s->result.preposition_after)
        return OBJECT_CONTEXT_STALE;
    e->bytes[12]=(uint8_t)c->after;e->object.preposition_byte=(uint8_t)c->after;
    r->mutation_generation++;
    return OBJECT_CONTEXT_OK;
}
