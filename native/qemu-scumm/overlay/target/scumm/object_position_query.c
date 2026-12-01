/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "object_position_query.h"
#include <string.h>

static uint16_t read_le16(const uint8_t *p) {
    return (uint16_t)(p[0] | ((uint16_t)p[1] << 8));
}

static ObjectPositionStatus needs(ObjectPositionResult *r, uint32_t bits) {
    r->status=OBJECT_POSITION_NEEDS_CONTEXT;
    r->needs=bits;
    return r->status;
}

static const OITableEntry *owner_entry(const OIContext *c, int32_t id) {
    int32_t index=c->version==0 ? (id&0xff) : id;
    for(size_t i=0;i<c->object_table_count;i++)
        if(c->object_table[i].present && c->object_table[i].id==index)
            return &c->object_table[i];
    return NULL;
}

static const ObjectContextEntry *local_source(const ObjectPositionContext *c,
                                              int32_t id, OIKind kind,
                                              uint16_t local_slot) {
    const ObjectContextRuntime *s=c->object_source;
    int32_t low=c->version==0 ? (id&0xff) : id;
    if(!s || !s->rows || s->row_count>OBJECT_CONTEXT_MAX_ROWS) return NULL;
    for(uint32_t i=0;i<s->row_count;i++) {
        const ObjectContextEntry *e=&s->rows[i];
        if(e->copy_kind==OBJECT_CONTEXT_LOCAL && e->object.local_present &&
           e->object.local_slot==local_slot && e->object.id==low &&
           e->object.kind==kind)
            return e;
    }
    return NULL;
}

static ObjectPositionStatus actor_position(const ActorLogicState *actors,
    uint32_t actor_id, bool require_current_room, ObjectPositionAxis axis,
    ObjectPositionResult *r) {
    if(!actors || !actors->actors)
        return needs(r,OBJECT_POSITION_NEED_ACTORS);
    if(actors->actor_count>256 || actor_id>=actors->actor_count)
        return r->status=OBJECT_POSITION_INVALID;
    const ActorLogicActor *a=&actors->actors[actor_id];
    if(require_current_room) {
        if(!actors->room_context_known) return needs(r,OBJECT_POSITION_NEED_ACTOR_ROOM);
        if(a->room!=actors->current_room) {
            r->status=OBJECT_POSITION_NOT_FOUND;
            r->value=-1;
            return r->status;
        }
    }
    r->status=OBJECT_POSITION_VALUE;
    r->value=axis==OBJECT_POSITION_X ? a->x : a->y;
    r->actor_result=1;
    return r->status;
}

static bool same_profile(const ObjectPositionContext *c) {
    if(!c || c->version>2 || c->dialect!=0) return false;
    if(c->version==0) return c->old_bundle==0;
    return c->old_bundle==1;
}

ObjectPositionStatus object_position_get(const ObjectPositionContext *c,
    int32_t resolved_id, ObjectPositionAxis axis, ObjectPositionResult *out) {
    if(!out) return OBJECT_POSITION_INVALID;
    memset(out,0,sizeof(*out));
    out->status=OBJECT_POSITION_INVALID;
    out->value=-1;
    out->object_id=resolved_id;
    out->axis=axis;
    out->location=OI_NOT_FOUND;
    if(!same_profile(c) || (axis!=OBJECT_POSITION_X && axis!=OBJECT_POSITION_Y)) {
        out->status=OBJECT_POSITION_UNSUPPORTED;
        return out->status;
    }
    /* Pinned getObjX/getObjY return zero before actor/object classification. */
    if(resolved_id<1) {
        out->status=OBJECT_POSITION_VALUE;
        out->value=0;
        return out->status;
    }

    OIKind kind=OI_FOREGROUND;
    if(c->version==0) {
        if(resolved_id<0 || resolved_id>0xffff || ((resolved_id>>8)&0xff)>OI_ACTOR)
            return out->status;
        kind=(OIKind)((resolved_id>>8)&0xff);
        if(kind==OI_ACTOR) {
            if(!c->actors || !c->actors->actors)
                return needs(out,OBJECT_POSITION_NEED_ACTORS);
            if((uint32_t)(resolved_id&0xff)>=c->actors->actor_count)
                return out->status=OBJECT_POSITION_INVALID;
            return actor_position(c->actors,(uint32_t)(resolved_id&0xff),false,axis,out);
        }
    } else {
        /* getObjX/Y calls objIsActor before whereIsObject. The engine's
         * initialized actor count is therefore needed even for a large ID. */
        if(!c->actors || !c->actors->actors)
            return needs(out,OBJECT_POSITION_NEED_ACTORS);
        if(c->actors->actor_count>256) return out->status=OBJECT_POSITION_INVALID;
        if(resolved_id>=0 && (uint32_t)resolved_id<c->actors->actor_count)
            return actor_position(c->actors,(uint32_t)resolved_id,false,axis,out);
    }

    if(!c->objects) return needs(out,OBJECT_POSITION_NEED_OBJECT_TABLE);
    if(c->objects->version!=c->version)
        return out->status=OBJECT_POSITION_INVALID;
    OIResult location;
    OIStatus oi=oi_where_is(c->objects,resolved_id,&location);
    if(oi==OI_NEEDS_CONTEXT) {
        uint32_t n=0;
        if(location.needs&OI_NEED_OBJECT_TABLE)n|=OBJECT_POSITION_NEED_OBJECT_TABLE;
        if(location.needs&OI_NEED_LOCAL_TABLE)n|=OBJECT_POSITION_NEED_LOCAL_TABLE;
        if(location.needs&OI_NEED_INVENTORY)n|=OBJECT_POSITION_NEED_INVENTORY;
        return needs(out,n?n:OBJECT_POSITION_NEED_OBJECT_TABLE);
    }
    if(oi==OI_MISSING) return needs(out,OBJECT_POSITION_NEED_OBJECT_TABLE);
    if(oi!=OI_OK) return out->status=OBJECT_POSITION_INVALID;
    out->object_id=location.object_id;
    out->location=location.location;
    out->local_slot=location.local_slot;
    if(location.location==OI_NOT_FOUND) {
        out->status=OBJECT_POSITION_NOT_FOUND;
        out->value=-1;
        return out->status;
    }

    if(location.location==OI_INVENTORY) {
        const OITableEntry *owner=owner_entry(c->objects,location.object_id);
        if(!owner || !owner->owner_known) return needs(out,OBJECT_POSITION_NEED_OBJECT_TABLE);
        /* v0 owner bytes do not carry the typed actor-object identity. */
        if(c->version==0 || !c->actors || !c->actors->actors ||
           owner->owner>=c->actors->actor_count) {
            out->status=OBJECT_POSITION_NOT_FOUND;
            out->value=-1;
            return out->status;
        }
        out->inventory_owner_actor=1;
        return actor_position(c->actors,owner->owner,true,axis,out);
    }

    if(!c->object_source || c->object_source->version!=c->version ||
       c->object_source->dialect!=c->dialect ||
       c->object_source->old_bundle!=c->old_bundle)
        return needs(out,OBJECT_POSITION_NEED_OBCD);
    const ObjectContextEntry *e=local_source(c,location.object_id,kind,location.local_slot);
    if(!e || !e->bytes_available || !e->bytes || e->source_size<2 ||
       e->source_version!=c->version || e->source_dialect!=c->dialect ||
       e->source_old_bundle!=c->old_bundle)
        return needs(out,OBJECT_POSITION_NEED_OBCD);
    const uint8_t *b=e->bytes;
    size_t n=e->source_size;
    int32_t x,y;
    if(c->version==0) {
        if(n<13 || read_le16(b)!=n || b[4]!=(uint8_t)(location.object_id&0xff) ||
           b[5]!=(uint8_t)kind)
            return out->status=OBJECT_POSITION_INVALID;
        if((b[12]&7)==0) {
            x=(int32_t)b[6]*8+((int32_t)b[8]*8)/2;
            y=(int32_t)(b[7]&0x7f)*8+(int32_t)(b[12]&0xf8)/2;
        } else {
            x=(int32_t)b[10]*8;
            y=(int32_t)(b[11]&0x1f)*8;
        }
    } else {
        if(n<14 || read_le16(b)!=n || read_le16(b+4)!=(uint16_t)location.object_id ||
           kind!=OI_FOREGROUND)
            return out->status=OBJECT_POSITION_INVALID;
        x=(int32_t)b[11]*8;
        y=(int32_t)(b[12]&0x1f)*8;
    }
    out->status=OBJECT_POSITION_VALUE;
    out->value=axis==OBJECT_POSITION_X ? (x>>3) : (y>>1);
    out->source_kind=e->source_kind;
    out->source_offset=e->source_offset;
    out->source_size=e->source_size;
    out->source_local_slot=e->source_local_slot;
    out->source_view_id=e->source_view_id;
    out->source_generation=e->source_generation;
    out->source_id=e->source_id;
    memcpy(out->source_sha256,e->source_sha256,sizeof out->source_sha256);
    return out->status;
}
