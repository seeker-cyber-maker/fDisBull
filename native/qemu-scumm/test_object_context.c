/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/object_context.h"
#include "overlay/target/scumm/transaction.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static const uint8_t room[32]={0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31};
static bool verify(const uint8_t *bytes,uint32_t size,const char *sha,void *opaque){
    (void)opaque;
    if(size==32&&strcmp(sha,"630dcd2966c4336691125448bbb25b4ff412a49c732db2c8abc1b8581bd710dd")==0)return memcmp(bytes,room,32)==0;
    if(size==16&&strcmp(sha,"570456796ff036c6f2c6198041a80be940436318e8143c286724f9bcb3b5ea3c")==0)return memcmp(bytes,room+4,16)==0;
    return false;
}
static bool verify_object_span(const ObjectContextRowSpec *row,const FullResourceEntry *resource,void *opaque){
    (void)opaque;
    return row&&resource&&resource->kind==FULL_RESOURCE_ROOM&&resource->id==10&&
      ((row->copy_kind==OBJECT_CONTEXT_LOCAL&&row->object_id==1&&row->source.source_local_slot==1)||
       (row->copy_kind==OBJECT_CONTEXT_INVENTORY&&row->object_id==2&&row->source.source_local_slot==2));
}
static bool digest(const uint8_t *bytes,size_t size,char out[65],void *opaque){
    (void)opaque;uint64_t h=1469598103934665603ull;
    for(size_t i=0;i<size;i++){h^=bytes[i];h*=1099511628211ull;}
    for(unsigned i=0;i<8;i++)snprintf(out+i*8,9,"%08x",(unsigned)(h>>(i%2?32:0)));
    out[64]=0;return true;
}
static void unhex(const char *s,uint8_t out[32]){for(unsigned i=0;i<32;i++){unsigned x=0;(void)sscanf(s+i*2,"%2x",&x);out[i]=(uint8_t)x;}}
static bool validate(const ObjectContextCallsite *c,void *opaque){(void)opaque;return c->view_id==90&&c->pc==1&&c->next_pc==4&&c->slot_generation==5;}
static ObjectContextSourceSpan span(void){
    ObjectContextSourceSpan s={.resource_kind=FULL_RESOURCE_ROOM,.resource_id=10,.view_id=23,.generation=3,.version=2,.dialect=FULL_RESOURCE_CLASSIC,.old_bundle=1,.offset=4,.size=16};
    strcpy(s.resource_sha256,"630dcd2966c4336691125448bbb25b4ff412a49c732db2c8abc1b8581bd710dd");
    strcpy(s.span_sha256,"570456796ff036c6f2c6198041a80be940436318e8143c286724f9bcb3b5ea3c");return s;
}
static ObjectContextRuntime *admit(const ObjectContextSpec *spec,FullResourceRuntime *catalog){
    ObjectContextRuntime *r=NULL;assert(object_context_admit(spec,catalog,verify,NULL,verify_object_span,NULL,&r)==OBJECT_CONTEXT_OK);assert(r);return r;
}
int main(void){
    FullResourceEntry resource={.kind=FULL_RESOURCE_ROOM,.id=10,.backing=FULL_RESOURCE_BACKING_AVAILABLE,.bytes=room,.size=32};
    resource.identity.view_id=23;resource.identity.generation=3;
    unhex("630dcd2966c4336691125448bbb25b4ff412a49c732db2c8abc1b8581bd710dd",resource.identity.sha256);
    FullResourceRuntime resource_runtime={.catalog={.entries=&resource,.entry_count=1,.resource_count={0,11,0,0,0},.bounds_known={0,1,0,0,0},.entries_complete={0,1,0,0,0}},.version=2,.dialect=FULL_RESOURCE_CLASSIC,.reset_epoch=4,.initialized=true};
    ObjectContextRowSpec rows[2]={
      {.object_id=1,.object_kind=OI_FOREGROUND,.copy_kind=OBJECT_CONTEXT_LOCAL,.slot=1,.present=1,.bytes_available=1,.source={0}},
      {.object_id=2,.object_kind=OI_FOREGROUND,.copy_kind=OBJECT_CONTEXT_INVENTORY,.slot=0,.present=1,.bytes_available=1,.source={0}}
    };
    rows[0].source=span();rows[0].source.source_local_slot=1;
    rows[1].source=span();rows[1].source.source_local_slot=2;
    int32_t ids[2]={2,0};
    ObjectContextSpec spec={.version=2,.dialect=FULL_RESOURCE_CLASSIC,.old_bundle=1,.initial_epoch=4,.global_object_count=3,
      .row_count=2,.inventory_capacity=2,.inventory_count=1,.rows=rows,.inventory_ids=ids,
      .local_complete=1,.inventory_complete=1};
    strcpy(spec.catalog_sha256,"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa");
    strcpy(spec.expected_catalog_sha256,spec.catalog_sha256);
    strcpy(resource_runtime.catalog_sha256,spec.catalog_sha256);
    ObjectContextRuntime *runtime=admit(&spec,&resource_runtime);
    uint8_t owner[3]={0,0x0f,7},state[3]={0,3,0},initial_owner[3]={0,0x0f,7},initial_state[3]={0,3,0};
    ObjectContextBindings bindings={.owner=owner,.state=state,.table_count=3,.owner_known=1,.state_known=1,
      .object_table_known=1,.local_table_known=1,.ego_owner_known=1,.ego_owner=2};
    OIContext logical;assert(object_context_bind(runtime,&bindings,&logical)==OBJECT_CONTEXT_OK);
    OIRequest getp={.operation=OI_GET_PREPOSITION,.resolved_id=1};OIResult result;
    assert(oi_execute(&logical,&getp,&result)==OI_OK&&result.result_value==0);
    ObjectContextCallsite call={.version=2,.dialect=FULL_RESOURCE_CLASSIC,.old_bundle=1,.operation=OI_SET_PREPOSITION,
      .resolved_id=1,.resolved_secondary=3,.view_id=90,.pc=1,.next_pc=4,.slot_generation=5,.object_epoch=4,.slot=0};
    strcpy(call.code_sha256,"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb");
    strcpy(call.catalog_sha256,spec.catalog_sha256);
    ObjectContextStage staged;assert(object_context_stage(runtime,&call,&bindings,validate,NULL,&staged)==OBJECT_CONTEXT_OK);
    assert(staged.result.has_preposition_delta&&staged.result.preposition_after==0x70&&staged.no_pending_hooks);
    assert(staged.change_count==1&&staged.changes[0].domain==SCUMM_CHANGE_OBJECT&&
      staged.changes[0].field==OBJECT_CONTEXT_SCENE_PREPOSITION&&staged.changes[0].before==16&&staged.changes[0].after==112);
    assert(staged.changes[0].source_local_slot==1&&staged.changes[0].source_offset==4&&
      staged.changes[0].source_size==16&&staged.changes[0].source_version==2&&
      staged.changes[0].source_dialect==FULL_RESOURCE_CLASSIC&&staged.changes[0].source_old_bundle==1);
    ObjectContextStage tampered=staged;ObjectContextChange altered=*staged.changes;
    tampered.changes=&altered;tampered.result.preposition_after=0x90;altered.after=0x90;
    assert(object_context_apply_preposition(runtime,&tampered,validate,NULL)==OBJECT_CONTEXT_INVALID);
    tampered=staged;altered=*staged.changes;tampered.changes=&altered;altered.source_offset++;
    assert(object_context_apply_preposition(runtime,&tampered,validate,NULL)==OBJECT_CONTEXT_STALE);
    assert(object_context_apply_preposition(runtime,&staged,validate,NULL)==OBJECT_CONTEXT_OK);
    assert(object_context_bind(runtime,&bindings,&logical)==OBJECT_CONTEXT_OK);
    assert(oi_execute(&logical,&getp,&result)==OI_OK&&result.result_value==3);
    object_context_stage_clear(&staged);
    call.operation=OI_SET_PREPOSITION;call.resolved_id=2;call.resolved_secondary=1;
    assert(object_context_stage(runtime,&call,&bindings,validate,NULL,&staged)==OBJECT_CONTEXT_OK);
    assert(staged.change_count==1&&staged.changes[0].copy_kind==OBJECT_CONTEXT_INVENTORY&&
      staged.changes[0].slot==0&&staged.changes[0].source_local_slot==2);
    assert(object_context_apply_preposition(runtime,&staged,validate,NULL)==OBJECT_CONTEXT_OK);
    object_context_stage_clear(&staged);
    call.operation=OI_CLASS_TEST;call.resolved_id=1;call.resolved_secondary=10;
    assert(object_context_stage(runtime,&call,&bindings,validate,NULL,&staged)==OBJECT_CONTEXT_OK);
    assert(!staged.result.branch_taken&&staged.change_count==0);object_context_stage_clear(&staged);
    call.operation=OI_CLASS_TEST;call.resolved_id=2;call.resolved_secondary=1;
    assert(object_context_stage(runtime,&call,&bindings,validate,NULL,&staged)==OBJECT_CONTEXT_OK);
    assert(staged.result.branch_taken);object_context_stage_clear(&staged);
    call.operation=OI_CLASS_TEST;call.resolved_id=1;bindings.owner_known=0;
    assert(object_context_stage(runtime,&call,&bindings,validate,NULL,&staged)==OBJECT_CONTEXT_NEEDS_CONTEXT);
    assert(staged.result.status==OI_NEEDS_CONTEXT&&(staged.result.needs&OI_NEED_OBJECT_TABLE));object_context_stage_clear(&staged);
    bindings.owner_known=1;call.operation=OI_PICKUP;call.resolved_id=1;call.resolved_secondary=0;
    assert(object_context_stage(runtime,&call,&bindings,validate,NULL,&staged)==OBJECT_CONTEXT_HOOKS_PENDING);
    uint8_t expected_copy[16];memcpy(expected_copy,room+4,16);expected_copy[12]=0x70;
    assert(staged.inventory_copy_size==16&&memcmp(staged.inventory_copy,expected_copy,16)==0&&staged.inventory_copy_slot==1);
    assert((staged.required_hooks&(OBJECT_CONTEXT_HOOK_DIRTY_OBJECT_RECT|OBJECT_CONTEXT_HOOK_CLEAR_DRAW_QUEUE|OBJECT_CONTEXT_HOOK_REDRAW_INVENTORY))==
      (OBJECT_CONTEXT_HOOK_DIRTY_OBJECT_RECT|OBJECT_CONTEXT_HOOK_CLEAR_DRAW_QUEUE|OBJECT_CONTEXT_HOOK_REDRAW_INVENTORY));
    assert(runtime->inventory_ids[1]==0&&owner[1]==0x0f&&state[1]==3); /* stage is non-mutating */
    object_context_stage_clear(&staged);
    char d1[65],d2[65];assert(object_context_snapshot_digest(runtime,owner,state,3,digest,NULL,d1));
    assert(object_context_snapshot_digest(runtime,owner,state,3,digest,NULL,d2)&&strcmp(d1,d2)==0);
    owner[1]=3;assert(object_context_snapshot_digest(runtime,owner,state,3,digest,NULL,d2)&&strcmp(d1,d2)!=0);owner[1]=0x0f;
    assert(object_context_reset(runtime,4,5,owner,state,initial_owner,initial_state,3)==OBJECT_CONTEXT_OK);
    assert(runtime->rows[0].bytes[12]==16&&owner[1]==0x0f&&state[1]==3&&runtime->epoch==5);
    assert(object_context_reset(runtime,4,6,owner,state,initial_owner,initial_state,3)==OBJECT_CONTEXT_STALE);
    object_context_free(runtime);
    ObjectContextRowSpec duplicate_rows[3]={
      {.object_id=1,.object_kind=OI_FOREGROUND,.copy_kind=OBJECT_CONTEXT_LOCAL,.slot=1,.present=1,.bytes_available=1},
      {.object_id=2,.object_kind=OI_FOREGROUND,.copy_kind=OBJECT_CONTEXT_INVENTORY,.slot=0,.present=1,.bytes_available=1},
      {.object_id=2,.object_kind=OI_FOREGROUND,.copy_kind=OBJECT_CONTEXT_INVENTORY,.slot=1,.present=1,.bytes_available=1}
    };
    duplicate_rows[0].source=span();duplicate_rows[0].source.source_local_slot=1;
    duplicate_rows[1].source=span();duplicate_rows[1].source.source_local_slot=2;
    duplicate_rows[2].source=span();duplicate_rows[2].source.source_local_slot=2;
    int32_t duplicate_ids[2]={2,2};ObjectContextSpec duplicate_spec=spec;
    duplicate_spec.rows=duplicate_rows;duplicate_spec.row_count=3;duplicate_spec.inventory_capacity=2;
    duplicate_spec.inventory_count=2;duplicate_spec.inventory_ids=duplicate_ids;
    runtime=admit(&duplicate_spec,&resource_runtime);
    uint8_t duplicate_owner[3]={0,0x0f,7},duplicate_state[3]={0,0,0};
    ObjectContextBindings duplicate_bindings={.owner=duplicate_owner,.state=duplicate_state,.table_count=3,
      .owner_known=1,.state_known=1,.object_table_known=1,.local_table_known=1};
    call.operation=OI_SET_OWNER;call.resolved_id=2;call.resolved_secondary=0;call.object_epoch=4;
    assert(object_context_stage(runtime,&call,&duplicate_bindings,validate,NULL,&staged)==OBJECT_CONTEXT_HOOKS_PENDING);
    assert(staged.change_count==2&&staged.changes[0].field==SCUMM_OBJECT_OWNER&&
      staged.changes[1].field==OBJECT_CONTEXT_INVENTORY_ID&&staged.changes[1].slot==0);
    object_context_stage_clear(&staged);object_context_free(runtime);
    ObjectContextRuntime *bad=NULL;ObjectContextSpec broken=spec;
    broken.rows=rows+1;broken.row_count=1;broken.inventory_capacity=0;broken.inventory_count=0;broken.inventory_ids=NULL;
    assert(object_context_admit(&broken,&resource_runtime,verify,NULL,verify_object_span,NULL,&bad)==OBJECT_CONTEXT_INVALID&&bad==NULL);
    ObjectContextRowSpec invalid_row=rows[0];invalid_row.copy_kind=9;
    broken.rows=&invalid_row;broken.row_count=1;broken.inventory_capacity=0;
    assert(object_context_admit(&broken,&resource_runtime,verify,NULL,verify_object_span,NULL,&bad)==OBJECT_CONTEXT_INVALID&&bad==NULL);
    ObjectContextRowSpec wrong_profile=rows[0];wrong_profile.source=span();
    wrong_profile.source.source_local_slot=1;wrong_profile.source.version=1;
    broken=spec;broken.rows=&wrong_profile;broken.row_count=1;broken.inventory_capacity=0;
    broken.inventory_count=0;broken.inventory_ids=NULL;
    assert(object_context_admit(&broken,&resource_runtime,verify,NULL,verify_object_span,NULL,&bad)==OBJECT_CONTEXT_INVALID&&bad==NULL);
    wrong_profile.source=span();wrong_profile.source.source_local_slot=1;
    broken=spec;broken.old_bundle=0;broken.rows=&wrong_profile;broken.row_count=1;
    broken.inventory_capacity=0;broken.inventory_count=0;broken.inventory_ids=NULL;
    assert(object_context_admit(&broken,&resource_runtime,verify,NULL,verify_object_span,NULL,&bad)==OBJECT_CONTEXT_INVALID&&bad==NULL);
    int32_t sparse_ids[2]={0,2};ObjectContextRowSpec empty_inventory={
      .object_id=0,.object_kind=OI_FOREGROUND,.copy_kind=OBJECT_CONTEXT_INVENTORY,.slot=0,.present=1};
    broken=spec;broken.rows=&empty_inventory;broken.row_count=1;broken.inventory_ids=sparse_ids;
    broken.inventory_count=1;broken.inventory_capacity=2;
    assert(object_context_admit(&broken,&resource_runtime,verify,NULL,verify_object_span,NULL,&bad)==OBJECT_CONTEXT_INVALID&&bad==NULL);
    FullResourceRuntime v0_resources=resource_runtime;v0_resources.version=0;
    ObjectContextSpec v0_spec=spec;v0_spec.version=0;v0_spec.old_bundle=0;v0_spec.row_count=0;v0_spec.rows=NULL;
    v0_spec.inventory_capacity=0;v0_spec.inventory_count=0;v0_spec.inventory_ids=NULL;
    v0_spec.global_object_count=256;
    runtime=admit(&v0_spec,&v0_resources);
    uint8_t v0_owner[256]={0},v0_state[256]={0};v0_owner[1]=9;
    ObjectContextBindings v0_bindings={.owner=v0_owner,.state=v0_state,.table_count=256,
      .owner_known=1,.state_known=1,.object_table_known=1,.local_table_known=1};
    call.version=0;call.dialect=FULL_RESOURCE_CLASSIC;call.old_bundle=0;call.operation=OI_GET_OWNER;call.resolved_id=0;call.resolved_secondary=0;call.object_epoch=4;
    assert(object_context_stage(runtime,&call,&v0_bindings,validate,NULL,&staged)==OBJECT_CONTEXT_NEEDS_CONTEXT);
    assert(staged.result.needs==OI_NEED_COMMAND_OBJECT);object_context_stage_clear(&staged);
    v0_bindings.command_object_known=1;v0_bindings.command_object=1;
    assert(object_context_stage(runtime,&call,&v0_bindings,validate,NULL,&staged)==OBJECT_CONTEXT_OK);
    assert(staged.result.result_value==9);object_context_stage_clear(&staged);object_context_free(runtime);
    broken=spec;rows[0].source.generation=4;
    assert(object_context_admit(&broken,&resource_runtime,verify,NULL,verify_object_span,NULL,&bad)==OBJECT_CONTEXT_PROVENANCE&&bad==NULL);
    puts("object context assertions passed");return 0;
}
