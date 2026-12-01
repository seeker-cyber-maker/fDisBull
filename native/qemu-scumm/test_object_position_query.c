/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "object_position_query.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static const char hash[65]="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";

static void entry_init(ObjectContextEntry *e, OIKind kind, int id, uint16_t slot,
                       uint8_t *bytes, uint16_t size, unsigned version) {
    memset(e,0,sizeof(*e));
    e->object.id=id;e->object.kind=kind;e->object.local_slot=slot;
    e->object.local_present=true;e->object.obcd_known=true;
    e->copy_kind=OBJECT_CONTEXT_LOCAL;e->bytes_available=1;e->bytes=bytes;
    e->source_size=size;e->source_offset=0x123;e->source_local_slot=slot;
    e->source_kind=FULL_RESOURCE_ROOM;e->source_id=5;e->source_view_id=(UINT64_C(1)<<29)+5;
    e->source_generation=9;e->source_version=(uint8_t)version;e->source_dialect=0;
    e->source_old_bundle=(uint8_t)(version!=0);memcpy(e->source_sha256,hash,65);
}

static void room_context(unsigned version, int id, OIKind kind, uint8_t *bytes,
                         uint16_t size, OIContext *oi, OIObject *local,
                         OITableEntry *table, ObjectContextRuntime *source,
                         ObjectContextEntry *entry, ObjectPositionContext *pos) {
    entry_init(entry,kind,version==0?(id&0xff):id,1,bytes,size,version);
    *local=entry->object;
    memset(table,0,sizeof(*table));table->id=version==0?(id&0xff):id;
    table->present=true;table->owner_known=true;table->owner=15;
    memset(oi,0,sizeof(*oi));oi->version=version;oi->local_objects=local;oi->local_object_count=1;
    oi->object_table=table;oi->object_table_count=1;oi->global_object_count=20;
    oi->object_table_known=true;oi->local_table_known=true;oi->inventory_known=true;
    memset(source,0,sizeof(*source));source->version=(uint8_t)version;source->dialect=0;
    source->old_bundle=(uint8_t)(version!=0);source->rows=entry;source->row_count=1;
    *pos=(ObjectPositionContext){(uint8_t)version,0,(uint8_t)(version!=0),oi,source,NULL};
}

static void object_v2(uint8_t b[14], uint16_t id, uint8_t walkx, uint8_t walky) {
    memset(b,0,14);b[0]=14;b[4]=(uint8_t)id;b[5]=(uint8_t)(id>>8);
    b[7]=99;b[8]=11;b[9]=10;b[11]=walkx;b[12]=walky;b[13]=3;
}
static void object_v0(uint8_t b[13], uint8_t id, OIKind kind,
                      uint8_t walkx, uint8_t walky, uint8_t direction) {
    memset(b,0,13);b[0]=13;b[4]=id;b[5]=(uint8_t)kind;
    b[6]=50;b[7]=20;b[8]=10;b[10]=walkx;b[11]=walky;b[12]=(uint8_t)(direction|0x40);
}

static void test_v2_room_object_coordinates(void) {
    OIContext oi;OIObject local;OITableEntry table;ObjectContextRuntime source;
    ObjectContextEntry entry;ObjectPositionContext c;uint8_t bytes[14];ObjectPositionResult r;
    ActorLogicActor actor_rows[1]={{0}};ActorLogicState actors={0};
    actors.actors=actor_rows;actors.actor_count=1;
    object_v2(bytes,7,200,20);room_context(2,7,OI_FOREGROUND,bytes,14,&oi,&local,&table,&source,&entry,&c);
    c.actors=&actors;
    ObjectPositionStatus sx=object_position_get(&c,7,OBJECT_POSITION_X,&r);
    assert(sx==OBJECT_POSITION_VALUE&&r.value==200);
    assert(r.location==OI_ROOM&&r.local_slot==1&&r.source_offset==0x123&&r.source_view_id==(UINT64_C(1)<<29)+5);
    assert(object_position_get(&c,7,OBJECT_POSITION_Y,&r)==OBJECT_POSITION_VALUE&&r.value==80);
    local.floating=true;entry.object.floating=true;
    assert(object_position_get(&c,7,OBJECT_POSITION_X,&r)==OBJECT_POSITION_VALUE&&r.location==OI_FLOATING);
    assert(object_position_get(&c,65536,OBJECT_POSITION_X,&r)==OBJECT_POSITION_NOT_FOUND&&r.value==-1);
    assert(object_position_get(&c,0,OBJECT_POSITION_Y,&r)==OBJECT_POSITION_VALUE&&r.value==0);
}

static void test_v0_typed_identity_and_center_fallback(void) {
    OIContext oi;OIObject local;OITableEntry table;ObjectContextRuntime source;
    ObjectContextEntry entry;ObjectPositionContext c;uint8_t bytes[13];ObjectPositionResult r;
    int32_t bg0=(OI_BACKGROUND<<8)|0;
    object_v0(bytes,0,OI_BACKGROUND,10,8,0);
    room_context(0,bg0,OI_BACKGROUND,bytes,13,&oi,&local,&table,&source,&entry,&c);
    assert(object_position_get(&c,bg0,OBJECT_POSITION_X,&r)==OBJECT_POSITION_VALUE&&r.value==55);
    assert(object_position_get(&c,bg0,OBJECT_POSITION_Y,&r)==OBJECT_POSITION_VALUE&&r.value==96);
    object_v0(bytes,0,OI_BACKGROUND,10,8,3);
    assert(object_position_get(&c,bg0,OBJECT_POSITION_X,&r)==OBJECT_POSITION_VALUE&&r.value==10);
    assert(object_position_get(&c,bg0,OBJECT_POSITION_Y,&r)==OBJECT_POSITION_VALUE&&r.value==32);
    assert(object_position_get(&c,0,OBJECT_POSITION_X,&r)==OBJECT_POSITION_VALUE&&r.value==0);
    assert(object_position_get(&c,-1,OBJECT_POSITION_Y,&r)==OBJECT_POSITION_VALUE&&r.value==0);
}

static void test_actor_paths_and_room_guard(void) {
    OIContext oi;OIObject local;OITableEntry table;ObjectContextRuntime source;
    ObjectContextEntry entry;ObjectPositionContext c;uint8_t bytes[14];ObjectPositionResult r;
    ActorLogicActor actor_rows[3]={{0}};ActorLogicState actors={0};
    actors.actors=actor_rows;actors.actor_count=3;actors.room_context_known=true;actors.current_room=5;
    actor_rows[1].x=-123;actor_rows[1].y=456;actor_rows[1].room=4;
    object_v2(bytes,7,20,5);room_context(2,7,OI_FOREGROUND,bytes,14,&oi,&local,&table,&source,&entry,&c);c.actors=&actors;
    assert(object_position_get(&c,1,OBJECT_POSITION_X,&r)==OBJECT_POSITION_VALUE&&r.value==-123);
    assert(r.actor_result&&r.location==OI_NOT_FOUND);
    table.owner=1;oi.inventory_ids=(int32_t[]){7};oi.inventory_slots=1;oi.inventory_count=1;
    assert(object_position_get(&c,7,OBJECT_POSITION_X,&r)==OBJECT_POSITION_NOT_FOUND&&r.value==-1);
    actor_rows[1].room=5;
    assert(object_position_get(&c,7,OBJECT_POSITION_X,&r)==OBJECT_POSITION_VALUE&&r.value==-123);
    assert(r.inventory_owner_actor);
    actors.room_context_known=false;
    assert(object_position_get(&c,7,OBJECT_POSITION_X,&r)==OBJECT_POSITION_NEEDS_CONTEXT&&
           r.needs==OBJECT_POSITION_NEED_ACTOR_ROOM);
    c.version=0;c.old_bundle=0;c.objects=NULL;c.object_source=NULL;c.actors=NULL;
    assert(object_position_get(&c,(OI_ACTOR<<8)|0,OBJECT_POSITION_Y,&r)==OBJECT_POSITION_NEEDS_CONTEXT&&
           r.needs==OBJECT_POSITION_NEED_ACTORS);
    c.actors=&actors;
    assert(object_position_get(&c,(OI_ACTOR<<8)|7,OBJECT_POSITION_Y,&r)==OBJECT_POSITION_INVALID);
    assert(object_position_get(&c,(OI_ACTOR<<8)|1,OBJECT_POSITION_Y,&r)==OBJECT_POSITION_VALUE&&r.value==456);
}

static void test_missing_provenance_and_profiles(void) {
    OIContext oi;OIObject local;OITableEntry table;ObjectContextRuntime source;
    ObjectContextEntry entry;ObjectPositionContext c;uint8_t bytes[14];ObjectPositionResult r;
    ActorLogicActor actors[1]={{0}};ActorLogicState actor_state={0};actor_state.actors=actors;actor_state.actor_count=1;
    object_v2(bytes,7,200,20);room_context(2,7,OI_FOREGROUND,bytes,14,&oi,&local,&table,&source,&entry,&c);c.actors=&actor_state;
    entry.bytes_available=0;
    assert(object_position_get(&c,7,OBJECT_POSITION_X,&r)==OBJECT_POSITION_NEEDS_CONTEXT&&
           r.needs==OBJECT_POSITION_NEED_OBCD);
    entry.bytes_available=1;entry.source_old_bundle=0;
    assert(object_position_get(&c,7,OBJECT_POSITION_X,&r)==OBJECT_POSITION_NEEDS_CONTEXT&&
           r.needs==OBJECT_POSITION_NEED_OBCD);
    c.dialect=1;
    assert(object_position_get(&c,7,OBJECT_POSITION_X,&r)==OBJECT_POSITION_UNSUPPORTED);
    c.dialect=0;c.old_bundle=0;
    assert(object_position_get(&c,7,OBJECT_POSITION_X,&r)==OBJECT_POSITION_UNSUPPORTED);
}

static void test_source_selection_and_missing_tables(void) {
    uint8_t low_bytes[14],high_bytes[14];object_v2(low_bytes,7,80,4);object_v2(high_bytes,7,160,8);
    OIObject local[2]={{0}};local[0]=(OIObject){.id=7,.local_slot=1,.kind=OI_FOREGROUND,.local_present=true};
    local[1]=(OIObject){.id=7,.local_slot=2,.kind=OI_FOREGROUND,.local_present=true};
    OITableEntry table={.id=7,.present=true,.owner_known=true,.owner=15};
    OIContext oi={.version=2,.local_objects=local,.local_object_count=2,.object_table=&table,
        .object_table_count=1,.global_object_count=20,.object_table_known=true,.local_table_known=true,.inventory_known=true};
    ObjectContextEntry entries[2]={{0}};entry_init(&entries[0],OI_FOREGROUND,7,1,low_bytes,14,2);
    entry_init(&entries[1],OI_FOREGROUND,7,2,high_bytes,14,2);
    ObjectContextRuntime source={.version=2,.dialect=0,.old_bundle=1,.rows=entries,.row_count=2};
    ActorLogicActor actor_row[1]={{0}};ActorLogicState actors={.actors=actor_row,.actor_count=1};
    ObjectPositionContext c={2,0,1,&oi,&source,&actors};ObjectPositionResult r;
    assert(object_position_get(&c,7,OBJECT_POSITION_X,&r)==OBJECT_POSITION_VALUE&&r.value==160);
    assert(r.local_slot==2&&r.source_local_slot==2);
    oi.local_table_known=false;
    assert(object_position_get(&c,7,OBJECT_POSITION_X,&r)==OBJECT_POSITION_NEEDS_CONTEXT&&
           r.needs==OBJECT_POSITION_NEED_LOCAL_TABLE);
    oi.local_table_known=true;oi.object_table_known=false;
    assert(object_position_get(&c,7,OBJECT_POSITION_X,&r)==OBJECT_POSITION_NEEDS_CONTEXT&&
           r.needs==OBJECT_POSITION_NEED_OBJECT_TABLE);
}

int main(void) {
    test_v2_room_object_coordinates();test_v0_typed_identity_and_center_fallback();
    test_actor_paths_and_room_guard();test_missing_provenance_and_profiles();
    test_source_selection_and_missing_tables();
    puts("object position query: 5 groups passed");return 0;
}
