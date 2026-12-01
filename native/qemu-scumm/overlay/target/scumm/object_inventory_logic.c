/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "object_inventory_logic.h"
#include <string.h>

/* Source basis: pinned ScummVM commit 38af1883a2eb7a622c31bfc3708888bbcc47db48.
 * object.h:27-45; object.cpp:331-369, 550-580, 1332-1360;
 * script_v0.cpp:768-784, 826-829, 981-991;
 * script_v2.cpp:573-600, 1067-1081, 1466-1473, 1587-1612. */
static bool valid_context(const OIContext *c) {
    return c && c->version<=2 && c->global_object_count>=0 && c->global_object_count<=65536 &&
           (!c->local_object_count||c->local_objects) && (!c->object_table_count||c->object_table) &&
           (!c->inventory_slots||c->inventory_ids) && c->inventory_slots<=65535 &&
           c->object_table_count<=65536 && c->local_object_count<=65535;
}
static int32_t canonical_id(const OIContext *c,int32_t v,OIKind *kind) {
    if(c->version==0){
        if(v<0||v>0xffff)return -1;
        int32_t type=v>>8;
        if(type>OI_ACTOR)return -1;
        *kind=(OIKind)type;return v;
    }
    if(c->version>0 && c->version<3){*kind=OI_FOREGROUND;return v;}
    if(v<0||v>65535)return -1;
    *kind=OI_FOREGROUND;return v;
}
OIStatus oi_resolve_identity(const OIContext *ctx,int32_t value,bool zero_uses_command_object,int32_t *out_id,OIKind *out_kind){
    if(!valid_context(ctx)||!out_id||!out_kind)return OI_INVALID;
    if(ctx->version==0&&value==0&&zero_uses_command_object)value=ctx->command_object;
    int32_t id=canonical_id(ctx,value,out_kind);if(id<0&&ctx->version==0)return OI_INVALID;*out_id=id;return OI_OK;
}
static int32_t table_index(unsigned version,int32_t id){return version==0?(id&0xff):id;}
static const OITableEntry *table_entry(const OIContext *c,int32_t id){
    int32_t index=table_index(c->version,id);
    if(index<0||index>=c->global_object_count)return NULL;
    for(size_t i=0;i<c->object_table_count;i++)if(c->object_table[i].present&&c->object_table[i].id==index)return &c->object_table[i];
    return NULL;
}
static bool is_global_id(const OIContext *c,int32_t id){
    int32_t index=table_index(c->version,id);
    return index>=0&&index<c->global_object_count;
}
static const OIObject *local_entry(const OIContext *c,int32_t id,OIKind kind){
    int32_t low=c->version==0?(id&0xff):id;const OIObject *found=NULL;
    for(size_t i=0;i<c->local_object_count;i++){
        const OIObject *o=&c->local_objects[i];
        if(o->local_slot>0&&o->id==low&&o->kind==kind&&o->local_present&&(!found||o->local_slot>found->local_slot))found=o;
    }
    return found;
}
static bool any_floating_match(const OIContext *c,int32_t id,OIKind kind){
    int32_t low=c->version==0?(id&0xff):id;
    for(size_t i=0;i<c->local_object_count;i++){
        const OIObject *o=&c->local_objects[i];
        if(o->id==low&&o->kind==kind&&o->local_present&&o->floating)return true;
    }
    return false;
}
static const OIObject *obcd_entry(const OIContext *c,int32_t id,OIKind kind,OILocation location){
    int32_t low=c->version==0?(id&0xff):id;
    if(location==OI_INVENTORY){
        for(size_t slot=0;slot<c->inventory_slots;slot++){
            if(c->inventory_ids[slot]!=id)continue;
            for(size_t i=0;i<c->local_object_count;i++){
                const OIObject *o=&c->local_objects[i];
                if(o->id==low&&o->kind==kind&&o->inventory_copy&&o->inventory_slot==slot)return o;
            }
            return NULL;
        }
        return NULL;
    }
    (void)low;
    if(location!=OI_ROOM&&location!=OI_FLOATING)return NULL;
    return local_entry(c,id,kind);
}
static const OIObject *obcd_entry_direct(const OIContext *c,int32_t id,OIKind kind,bool *needs_context,uint32_t *need_bit,bool *invalid){
    int32_t low=c->version==0?(id&0xff):id;
    bool inventory=false;
    if(c->version!=0||kind==OI_FOREGROUND){
        if(!c->object_table_known){*needs_context=true;*need_bit=OI_NEED_OBJECT_TABLE;return NULL;}
        if(!is_global_id(c,id)){*invalid=true;return NULL;}
        const OITableEntry *entry=table_entry(c,id);
        if(!entry||!entry->owner_known){*needs_context=true;*need_bit=OI_NEED_OBJECT_TABLE;return NULL;}
        inventory=entry->owner!=0x0f;
    }
    if(!inventory){
        if(!c->local_table_known){*needs_context=true;*need_bit=OI_NEED_LOCAL_TABLE;return NULL;}
        return local_entry(c,id,kind);
    }
    if(!c->inventory_known){*needs_context=true;*need_bit=OI_NEED_INVENTORY;return NULL;}
    for(size_t slot=0;slot<c->inventory_slots;slot++){
        if(c->inventory_ids[slot]!=id)continue;
        for(size_t i=0;i<c->local_object_count;i++){
            const OIObject *o=&c->local_objects[i];
            if(o->id==low&&o->kind==kind&&o->inventory_copy&&o->inventory_slot==slot)return o;
        }
        *needs_context=true;*need_bit=OI_NEED_OBCD;return NULL;
    }
    return NULL;
}
static bool in_inventory(const OIContext *c,int32_t id){
    for(size_t i=0;i<c->inventory_slots;i++)if(c->inventory_ids[i]==id)return true;
    return false;
}
OIStatus oi_get_object_index(const OIContext *ctx,int32_t resolved_id,OIResult *out){
    if(!valid_context(ctx)||!out)return OI_INVALID;
    memset(out,0,sizeof(*out));out->result_value=-1;out->location=OI_NOT_FOUND;
    if(resolved_id<1||resolved_id>65535){out->status=OI_OK;return OI_OK;}
    OIKind kind;int32_t id;OIStatus s=oi_resolve_identity(ctx,resolved_id,false,&id,&kind);
    if(s!=OI_OK){out->status=s;return s;}out->object_id=id;
    if(id<1||id>65535){out->status=OI_OK;return OI_OK;}
    if(!ctx->local_table_known){out->status=OI_NEEDS_CONTEXT;out->needs=OI_NEED_LOCAL_TABLE;return out->status;}
    const OIObject *local=local_entry(ctx,id,kind);
    if(local&&local->local_present&&local->local_slot>0){out->local_slot=local->local_slot;out->result_value=local->local_slot;}
    out->status=OI_OK;return OI_OK;
}
OIStatus oi_where_is(const OIContext *ctx,int32_t resolved_id,OIResult *out){
    if(!valid_context(ctx)||!out)return OI_INVALID;
    memset(out,0,sizeof(*out));OIKind kind;int32_t id;OIStatus s=oi_resolve_identity(ctx,resolved_id,false,&id,&kind);
    if(s!=OI_OK){out->status=s;return s;}out->object_id=id;out->location=OI_NOT_FOUND;out->result_value=OI_NOT_FOUND;
    if(id<1||id>65535){out->status=OI_OK;return OI_OK;}
    if(ctx->version!=0||kind==OI_FOREGROUND){
        if(!is_global_id(ctx,id)){out->status=OI_OK;return OI_OK;}
        if(!ctx->object_table_known){out->status=OI_NEEDS_CONTEXT;out->needs=OI_NEED_OBJECT_TABLE;return out->status;}
        const OITableEntry *table=table_entry(ctx,id);
        if(!table||!table->owner_known){out->status=OI_MISSING;return OI_MISSING;}
        if(table->owner!=0x0f){
            if(!ctx->inventory_known){out->status=OI_NEEDS_CONTEXT;out->needs=OI_NEED_INVENTORY;return out->status;}
            if(in_inventory(ctx,id)){out->location=OI_INVENTORY;out->result_value=OI_INVENTORY;}
            out->status=OI_OK;return OI_OK;
        }
    }
    if(!ctx->local_table_known){out->status=OI_NEEDS_CONTEXT;out->needs=OI_NEED_LOCAL_TABLE;return out->status;}
    const OIObject *local=local_entry(ctx,id,kind);
    if(local&&local->local_present){out->local_slot=local->local_slot;out->location=local->floating?OI_FLOATING:OI_ROOM;out->result_value=out->location;}
    out->status=OI_OK;return OI_OK;
}
static OIStatus locate(const OIContext *c,const OIRequest *r,OIResult *o,bool zero_fallback){
    OIKind kind;int32_t id;OIStatus s=oi_resolve_identity(c,r->resolved_id,zero_fallback,&id,&kind);
    if(s!=OI_OK){o->status=s;return s;}o->object_id=id;return oi_where_is(c,id,o);
}
OIStatus oi_execute(const OIContext *ctx,const OIRequest *r,OIResult *out){
    if(!valid_context(ctx)||!r||!out||(unsigned)r->operation>OI_PICKUP)return OI_INVALID;
    memset(out,0,sizeof(*out));bool v0zero=ctx->version==0&&(r->operation==OI_GET_OWNER||r->operation==OI_SET_OWNER||r->operation==OI_PICKUP);
    OIStatus s;
    if(r->operation==OI_SET_PREPOSITION&&r->nes_platform){out->status=OI_UNCHANGED;return OI_UNCHANGED;}
    if(r->operation==OI_CLASS_TEST){
        OIKind k;int32_t id;s=oi_resolve_identity(ctx,r->resolved_id,false,&id,&k);
        if(s!=OI_OK){out->status=s;return s;}out->object_id=id;
        if(ctx->version==0){out->status=OI_INVALID;return OI_INVALID;}
        bool needs_context=false,invalid=false;uint32_t need_bit=OI_NEED_OBCD;
        const OIObject *data=obcd_entry_direct(ctx,id,k,&needs_context,&need_bit,&invalid);
        if(invalid){out->status=OI_INVALID;return OI_INVALID;}
        if(!data){out->branch_taken=!needs_context;out->status=needs_context?OI_NEEDS_CONTEXT:OI_OK;if(needs_context)out->needs=need_bit;return out->status;}
        if(!data->obcd_known){out->status=OI_NEEDS_CONTEXT;out->needs=OI_NEED_OBCD;return out->status;}
        out->branch_taken=!((data->class_bits&(uint32_t)r->secondary)==(uint32_t)r->secondary);out->status=OI_OK;return OI_OK;
    }
    if(r->operation==OI_PICKUP&&ctx->version!=0){
        OIKind k;int32_t id;s=oi_resolve_identity(ctx,r->resolved_id,false,&id,&k);
        if(s!=OI_OK){out->status=s;return s;}
        out->object_id=id;
        if(id<1){out->status=OI_INVALID;return OI_INVALID;}
        if(!ctx->local_table_known){out->status=OI_NEEDS_CONTEXT;out->needs=OI_NEED_LOCAL_TABLE;return out->status;}
        const OIObject *entry=local_entry(ctx,id,k);
        if(!entry){out->status=OI_UNCHANGED;return OI_UNCHANGED;}
    }
    if(r->operation==OI_GET_OWNER||r->operation==OI_SET_OWNER){
        OIKind k;int32_t id;s=oi_resolve_identity(ctx,r->resolved_id,v0zero,&id,&k);if(s!=OI_OK){out->status=s;return s;}out->object_id=id;out->location=OI_NOT_FOUND;
    }else{ s=locate(ctx,r,out,v0zero);if(s!=OI_OK){out->status=s;return s;} }
    OIKind kind=ctx->version==0?(OIKind)(out->object_id>>8):OI_FOREGROUND;
    const OIObject *local=local_entry(ctx,out->object_id,kind);
    const OITableEntry *table=table_entry(ctx,out->object_id);
    out->location=(OILocation)out->result_value;
    if(r->operation==OI_GET_LOCATION){out->status=OI_OK;return OI_OK;}
    if(r->operation==OI_GET_OWNER){
        if(kind!=OI_FOREGROUND){out->status=OI_INVALID;return OI_INVALID;}
        if(!is_global_id(ctx,out->object_id)){out->status=OI_INVALID;return OI_INVALID;}
        if(!ctx->object_table_known){out->status=OI_NEEDS_CONTEXT;out->needs=OI_NEED_OBJECT_TABLE;return out->status;}
        if(!table||!table->owner_known){out->status=OI_MISSING;return OI_MISSING;}
        out->result_value=table->owner;out->status=OI_OK;return OI_OK;
    }
    if(r->operation==OI_SET_OWNER){
        if(kind!=OI_FOREGROUND||out->object_id<=0||r->secondary<0||r->secondary>255){out->status=OI_INVALID;return OI_INVALID;}
        if(!is_global_id(ctx,out->object_id)){out->status=OI_INVALID;return OI_INVALID;}
        if(!ctx->object_table_known){out->status=OI_NEEDS_CONTEXT;out->needs=OI_NEED_OBJECT_TABLE;return out->status;}
        if(!table||!table->owner_known){out->status=OI_MISSING;return OI_MISSING;}
        if(r->secondary==0){
            if(table->owner==0x0f&&!ctx->local_table_known){out->status=OI_NEEDS_CONTEXT;out->needs=OI_NEED_LOCAL_TABLE;return out->status;}
            if(table->owner!=0x0f&&!ctx->inventory_known){out->status=OI_NEEDS_CONTEXT;out->needs=OI_NEED_INVENTORY;return out->status;}
        }
        out->has_owner_delta=true;out->owner_before=table->owner;out->owner_after=(uint8_t)r->secondary;out->redraw_inventory=true;out->needs|=OI_NEED_GAME_HOOK;
        if(r->secondary==0){
            out->stop_object_script=true;
            if(table->owner==0x0f){
                if(any_floating_match(ctx,out->object_id,kind))out->nuke_floating_object=true;
            }else{
                out->remove_inventory_entry=in_inventory(ctx,out->object_id);
                out->needs|=OI_NEED_INVENTORY;
            }
        }
        out->status=table->owner==out->owner_after?OI_UNCHANGED:OI_OK;return out->status;
    }
    if(r->operation==OI_GET_PREPOSITION||r->operation==OI_SET_PREPOSITION){
        if(ctx->version==0){out->status=OI_INVALID;return OI_INVALID;}
        if(out->location==OI_NOT_FOUND){if(r->operation==OI_GET_PREPOSITION){out->result_value=255;out->status=OI_OK;return OI_OK;}out->status=OI_UNCHANGED;return OI_UNCHANGED;}
        const OIObject *data=obcd_entry(ctx,out->object_id,kind,out->location);
        if(!data||!data->obcd_known){out->status=OI_NEEDS_CONTEXT;out->needs=OI_NEED_OBCD;return out->status;}
        if(r->operation==OI_GET_PREPOSITION){out->result_value=data->preposition_byte>>5;out->status=OI_OK;return OI_OK;}
        out->has_preposition_delta=true;out->preposition_before=data->preposition_byte;out->preposition_after=(uint8_t)((data->preposition_byte&0x1f)|((uint8_t)r->secondary<<5));out->status=out->preposition_after==out->preposition_before?OI_UNCHANGED:OI_OK;return out->status;
    }
    if(r->operation==OI_PICKUP){
        if(out->object_id<=0){out->status=OI_INVALID;return OI_INVALID;}
        if(out->location==OI_INVENTORY){out->status=OI_UNCHANGED;return OI_UNCHANGED;}
        if(ctx->version!=0&&(!local||!local->local_present)){out->status=OI_UNCHANGED;return OI_UNCHANGED;}
        if(kind!=OI_FOREGROUND){out->status=OI_INVALID;return OI_INVALID;}
        if(!ctx->inventory_known){out->status=OI_NEEDS_CONTEXT;out->needs=OI_NEED_INVENTORY;return out->status;}
        if(ctx->inventory_slots<ctx->inventory_capacity){out->status=OI_NEEDS_CONTEXT;out->needs=OI_NEED_INVENTORY;return out->status;}
        size_t selected=ctx->inventory_capacity;
        for(size_t i=0;i<ctx->inventory_capacity;i++)if(ctx->inventory_ids[i]==0){selected=i;break;}
        if(selected==ctx->inventory_capacity){out->status=OI_CAPACITY;return OI_CAPACITY;}
        if(!local||!local->obcd_known){out->status=OI_NEEDS_CONTEXT;out->needs=OI_NEED_OBCD;return out->status;}
        if(!ctx->ego_owner_known){out->status=OI_NEEDS_CONTEXT;out->needs=OI_NEED_EGO;return out->status;}
        if(!ctx->object_table_known||!table||!table->owner_known||!table->state_known){out->status=OI_NEEDS_CONTEXT;out->needs=OI_NEED_OBJECT_TABLE;return out->status;}
        out->has_owner_delta=true;out->owner_before=table->owner;out->owner_after=ctx->ego_owner;out->has_state_delta=true;out->state_before=table->state;out->state_after=(uint8_t)(table->state|0x0a);out->redraw_inventory=true;out->dirty_object_rect=true;out->clear_draw_queue=true;out->insert_inventory_entry=true;out->has_inventory_slot=true;out->inventory_slot=(uint16_t)selected;out->needs|=OI_NEED_GAME_HOOK;out->status=OI_OK;return OI_OK;
    }
    out->status=OI_INVALID;return OI_INVALID;
}
