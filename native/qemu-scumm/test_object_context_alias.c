/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/object_context.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static uint8_t room[64];
static bool verify_bytes(const uint8_t *bytes,uint32_t size,const char *sha,void *opaque) {
    (void)opaque;
    if(strcmp(sha,"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")==0)
        return bytes==room&&size==sizeof room;
    if(strcmp(sha,"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb")==0)
        return bytes>=room&&bytes<room+sizeof room&&size<=room+sizeof room-bytes;
    return false;
}
static bool verify_span(const ObjectContextRowSpec *row,const FullResourceEntry *resource,void *opaque) {
    (void)opaque;
    return row&&resource&&resource->kind==FULL_RESOURCE_ROOM&&resource->id==5&&
      row->object_id==1&&(row->source.source_local_slot==1||row->source.source_local_slot==2);
}
static ObjectContextSourceSpan source(uint32_t offset,uint16_t slot) {
    ObjectContextSourceSpan s={.resource_kind=FULL_RESOURCE_ROOM,.resource_id=5,
      .view_id=536870914,.generation=9,.source_local_slot=slot,.version=2,
      .dialect=FULL_RESOURCE_CLASSIC,.old_bundle=1,.offset=offset,.size=13};
    strcpy(s.resource_sha256,"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa");
    strcpy(s.span_sha256,"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb");
    return s;
}
int main(void) {
    for(unsigned i=0;i<sizeof room;i++)room[i]=(uint8_t)(i+1);
    room[32]=0x42;
    FullResourceEntry resource={.kind=FULL_RESOURCE_ROOM,.id=5,
      .backing=FULL_RESOURCE_BACKING_AVAILABLE,.bytes=room,.size=sizeof room};
    resource.identity.view_id=536870914;resource.identity.generation=9;
    memset(resource.identity.sha256,0xaa,sizeof resource.identity.sha256);
    FullResourceRuntime rr={.catalog={.entries=&resource,.entry_count=1,
      .resource_count={0,6,0,0,0},.bounds_known={0,1,0,0,0},
      .entries_complete={0,1,0,0,0}},.version=2,.dialect=FULL_RESOURCE_CLASSIC,
      .reset_epoch=1,.initialized=true};
    strcpy(rr.catalog_sha256,"dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd");
    ObjectContextRowSpec rows[3]={
      {.object_id=1,.object_kind=OI_FOREGROUND,.copy_kind=OBJECT_CONTEXT_LOCAL,.slot=1,.present=1,.bytes_available=1},
      {.object_id=1,.object_kind=OI_FOREGROUND,.copy_kind=OBJECT_CONTEXT_LOCAL,.slot=2,.present=1,.bytes_available=1},
      {.object_id=1,.object_kind=OI_FOREGROUND,.copy_kind=OBJECT_CONTEXT_INVENTORY,.slot=0,.present=1,.bytes_available=1}
    };
    rows[0].source=source(20,1);rows[1].source=source(20,2);rows[2].source=source(20,2);
    int32_t ids[1]={1};ObjectContextSpec spec={.version=2,.dialect=FULL_RESOURCE_CLASSIC,
      .old_bundle=1,.initial_epoch=1,.global_object_count=2,.row_count=3,
      .inventory_capacity=1,.inventory_count=1,.rows=rows,.inventory_ids=ids,
      .local_complete=1,.inventory_complete=1};
    strcpy(spec.catalog_sha256,rr.catalog_sha256);
    strcpy(spec.expected_catalog_sha256,rr.catalog_sha256);
    ObjectContextRuntime *runtime=NULL;
    assert(object_context_admit(&spec,&rr,verify_bytes,NULL,verify_span,NULL,&runtime)==OBJECT_CONTEXT_OK);
    assert(runtime&&runtime->rows[0].bytes==runtime->rows[1].bytes);
    assert(runtime->rows[2].bytes!=runtime->rows[0].bytes);
    runtime->rows[1].bytes[12]=0x57;
    assert(runtime->rows[0].bytes[12]==0x57); /* local alias sees same room memory */
    assert(runtime->rows[2].bytes[12]==0x42); /* inventory copy is independent */
    uint8_t owner[2]={0,0x0f},state[2]={0,0},initial_owner[2]={0,0x0f},initial_state[2]={0,0};
    assert(object_context_reset(runtime,1,2,owner,state,initial_owner,initial_state,2)==OBJECT_CONTEXT_OK);
    assert(runtime->rows[0].bytes==runtime->rows[1].bytes&&
      runtime->rows[0].bytes[12]==0x42&&runtime->rows[1].bytes[12]==0x42&&
      runtime->rows[2].bytes[12]==0x42);
    object_context_free(runtime);

    /* Partial local span overlaps cannot be represented by separate copies. */
    rows[1].source=source(25,2);spec.initial_epoch=1;
    runtime=NULL;
    assert(object_context_admit(&spec,&rr,verify_bytes,NULL,verify_span,NULL,&runtime)==OBJECT_CONTEXT_INVALID);
    assert(runtime==NULL);
    puts("object context alias assertions passed");return 0;
}
