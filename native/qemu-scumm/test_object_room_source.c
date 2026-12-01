/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/object_room_source.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

typedef struct VerifyFixture { const uint8_t *room; size_t size; unsigned whole,span; } VerifyFixture;
static bool verify(const uint8_t *bytes,uint32_t size,const char *hash,void *opaque) {
    VerifyFixture *v=opaque;
    if(bytes==v->room&&size==v->size){v->whole++;return strcmp(hash,
      "abababababababababababababababababababababababababababababababab")==0;}
    if(bytes>=v->room&&bytes<v->room+v->size&&size<=v->size-(size_t)(bytes-v->room)){
        size_t off=(size_t)(bytes-v->room);
        if((off==100&&(size==13||size==14))||(off==120&&(size==13||size==14))||
           (off==140&&(size==13||size==14))){v->span++;return strcmp(hash,
          "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc")==0;}
    }
    return false;
}
static void put16(uint8_t *p,unsigned v){p[0]=(uint8_t)v;p[1]=(uint8_t)(v>>8);}
static void fill(uint8_t *b,size_t n) {
    memset(b,0,n);put16(b,(unsigned)n);b[20]=2;
    put16(b+28,40);put16(b+30,50); /* OBIM offsets */
    put16(b+32,100);put16(b+34,120); /* OBCD offsets */
    put16(b+100,14);put16(b+104,0x1234);
    put16(b+120,14);put16(b+124,0x1234); /* duplicate ID remains a separate slot */
}
static ObjectContextRowSpec row(unsigned slot,unsigned offset,unsigned extent) {
    ObjectContextRowSpec r={0};r.object_id=0x1234;r.object_kind=OI_FOREGROUND;
    r.copy_kind=OBJECT_CONTEXT_LOCAL;r.bytes_available=1;r.slot=(uint16_t)slot;
    r.source.resource_kind=FULL_RESOURCE_ROOM;r.source.resource_id=3;
    r.source.view_id=536870913;r.source.generation=7;r.source.source_local_slot=(uint16_t)slot;
    r.source.version=2;r.source.dialect=FULL_RESOURCE_CLASSIC;r.source.old_bundle=1;
    r.source.offset=offset;r.source.size=extent;
    for(unsigned i=0;i<32;i++){r.source.resource_sha256[2*i]='a';r.source.resource_sha256[2*i+1]='b';}
    r.source.resource_sha256[64]=0;
    memset(r.source.span_sha256,'c',64);r.source.span_sha256[64]=0;return r;
}
int main(void) {
    uint8_t bytes[160];fill(bytes,sizeof bytes);VerifyFixture vf={bytes,sizeof bytes,0,0};
    uint8_t local_occupied[4]={1,0,0,0};
    ObjectRoomSourceProfile profile={.version=2,.dialect=FULL_RESOURCE_CLASSIC,.old_bundle=1,
      .resource_kind=FULL_RESOURCE_ROOM,.resource_id=3,.resource_view_id=536870913,.resource_generation=7,
      .local_slot_count=4,.local_slots_complete=1,.local_slot_occupied=local_occupied,
      .verify_bytes=verify,.verify_opaque=&vf};
    for(unsigned i=0;i<32;i++){profile.resource_sha256[2*i]='a';profile.resource_sha256[2*i+1]='b';}
    profile.resource_sha256[64]=0;
    FullResourceEntry entry={0};entry.kind=FULL_RESOURCE_ROOM;entry.id=3;
    entry.identity.view_id=536870913;entry.identity.generation=7;entry.backing=FULL_RESOURCE_BACKING_AVAILABLE;
    entry.bytes=bytes;entry.size=sizeof bytes;memset(entry.identity.sha256,0xab,32);
    ObjectContextRowSpec r0=row(1,100,14),r1=row(2,120,14);
    assert(object_room_verify_obcd_span(&r0,&entry,&profile));
    assert(object_room_verify_obcd_span(&r1,&entry,&profile));
    assert(vf.whole==2&&vf.span==2);

    /* Existing source slots shift physical assignment while raw directory
     * order and duplicate object IDs remain stable. Inventory slot is separate. */
    local_occupied[1]=1;
    ObjectContextRowSpec inventory_copy=row(0,120,14);
    inventory_copy.copy_kind=OBJECT_CONTEXT_INVENTORY;
    inventory_copy.source.source_local_slot=3;
    assert(object_room_verify_obcd_span(&inventory_copy,&entry,&profile));
    inventory_copy.source.source_local_slot=2;
    inventory_copy.source.offset=120;inventory_copy.source.size=14;
    assert(!object_room_verify_obcd_span(&inventory_copy,&entry,&profile));
    local_occupied[1]=0;

    ObjectContextRowSpec bad=r1;bad.source.source_local_slot=0;
    assert(!object_room_verify_obcd_span(&bad,&entry,&profile)); /* slot is authoritative */
    bad=r1;bad.source.offset=100;
    assert(!object_room_verify_obcd_span(&bad,&entry,&profile));
    bad=r1;bad.source.size=9;
    assert(!object_room_verify_obcd_span(&bad,&entry,&profile));
    bad=r1;bad.object_id=0x4321;
    assert(!object_room_verify_obcd_span(&bad,&entry,&profile));
    bad=r1;bad.source.resource_id=4;
    assert(!object_room_verify_obcd_span(&bad,&entry,&profile));
    bad=r1;bad.source.view_id++;
    assert(!object_room_verify_obcd_span(&bad,&entry,&profile));
    bad=r1;bad.source.generation++;
    assert(!object_room_verify_obcd_span(&bad,&entry,&profile));
    bad=r1;bad.source.resource_sha256[0]='f';
    assert(!object_room_verify_obcd_span(&bad,&entry,&profile));
    profile.resource_id=4;assert(!object_room_verify_obcd_span(&r1,&entry,&profile));profile.resource_id=3;
    profile.resource_sha256[0]='f';assert(!object_room_verify_obcd_span(&r1,&entry,&profile));
    profile.resource_sha256[0]='a';
    bad=r1;bad.source.span_sha256[0]='f';
    assert(!object_room_verify_obcd_span(&bad,&entry,&profile));
    profile.version=1;assert(!object_room_verify_obcd_span(&r1,&entry,&profile));
    ObjectContextRowSpec v1=r1;v1.source.version=1;
    assert(object_room_verify_obcd_span(&v1,&entry,&profile));
    fill(bytes,sizeof bytes);put16(bytes+104,0);
    ObjectContextRowSpec v1_reused=row(1,120,14);v1_reused.source.version=1;
    assert(object_room_verify_obcd_span(&v1_reused,&entry,&profile));
    fill(bytes,sizeof bytes);put16(bytes+120,13);
    assert(!object_room_verify_obcd_span(&v1,&entry,&profile));
    fill(bytes,sizeof bytes);
    profile.version=2;bad=r1;bad.source.version=1;
    assert(!object_room_verify_obcd_span(&bad,&entry,&profile));
    profile.old_bundle=0;assert(!object_room_verify_obcd_span(&r1,&entry,&profile));profile.old_bundle=1;
    bad=r1;bad.source.old_bundle=0;assert(!object_room_verify_obcd_span(&bad,&entry,&profile));
    profile.version=2;profile.dialect=FULL_RESOURCE_NES;
    assert(!object_room_verify_obcd_span(&r1,&entry,&profile));
    profile.dialect=FULL_RESOURCE_CLASSIC;entry.backing=FULL_RESOURCE_BACKING_NO_OFFSET;
    assert(!object_room_verify_obcd_span(&r1,&entry,&profile));
    entry.backing=FULL_RESOURCE_BACKING_AVAILABLE;
    profile.local_slots_complete=0;
    assert(!object_room_verify_obcd_span(&r1,&entry,&profile));
    profile.local_slots_complete=1;

    /* Parser rejects malformed directory and subresource extents even when a
     * caller's digest callback says the backing bytes are admissible. */
    put16(bytes,159);assert(!object_room_verify_obcd_span(&r1,&entry,&profile));
    fill(bytes,sizeof bytes);bytes[20]=255;
    assert(!object_room_verify_obcd_span(&r1,&entry,&profile));
    fill(bytes,sizeof bytes);put16(bytes+34,159);
    assert(!object_room_verify_obcd_span(&r1,&entry,&profile));
    fill(bytes,sizeof bytes);put16(bytes+120,65535);
    assert(!object_room_verify_obcd_span(&r1,&entry,&profile));
    fill(bytes,sizeof bytes);local_occupied[1]=local_occupied[2]=local_occupied[3]=1;
    assert(!object_room_verify_obcd_span(&r0,&entry,&profile)); /* no free physical slot */
    local_occupied[1]=local_occupied[2]=local_occupied[3]=0;

    /* A zero-ID occurrence does not occupy its allocated slot. The following
     * object therefore reuses slot 1 and becomes its final backing OBCD. */
    fill(bytes,sizeof bytes);put16(bytes+104,0);
    ObjectContextRowSpec reused=row(1,120,14);
    assert(object_room_verify_obcd_span(&reused,&entry,&profile));
    ObjectContextRowSpec phantom=row(2,120,14);
    assert(!object_room_verify_obcd_span(&phantom,&entry,&profile));
    /* Replay validates every preceding OBCD before binding a later slot. */
    fill(bytes,sizeof bytes);put16(bytes+32,65535);
    assert(!object_room_verify_obcd_span(&r1,&entry,&profile));

    /* Aliased OBCD pointers remain legal and are still validated as slot 1. */
    fill(bytes,sizeof bytes);put16(bytes+34,100);
    r1.source.offset=100;r1.source.size=14;
    assert(object_room_verify_obcd_span(&r1,&entry,&profile));

    puts("object room source assertions passed");return 0;
}
