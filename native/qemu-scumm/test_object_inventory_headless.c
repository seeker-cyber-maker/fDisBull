/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "overlay/target/scumm/object_inventory_headless.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct Fixture {
    ObjectContextRuntime ctx;
    ObjectContextEntry rows[6];
    OIObject oi[6];
    OITableEntry table[256];
    int32_t inventory[2],initial_inventory[2];
    uint8_t owner[256],state[256];
    ObjectContextBindings bindings;
    ScummRuntime runtime;
    ScummScheduler scheduler;
    ObjectInventoryGameProfile game;
    ObjectInventoryHeadlessInputs inputs;
    ObjectInventoryHeadlessUI ui;
} Fixture;
static const char hash[]="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
static bool validate(const ObjectContextCallsite *c,void *opaque) {
    const Fixture *f=opaque;
    return c&&f&&c->object_epoch==f->ctx.epoch&&c->version==f->ctx.version&&
       c->dialect==f->ctx.dialect&&c->old_bundle==f->ctx.old_bundle&&
       c->view_id==99&&(c->slot_generation==5||c->slot_generation==0)&&!strcmp(c->code_sha256,hash)&&
       !strcmp(c->catalog_sha256,hash);
}
static void fixture_init(Fixture *f,uint8_t owner_value) {
    memset(f,0,sizeof *f);ObjectContextRuntime *c=&f->ctx;
    c->version=2;c->dialect=FULL_RESOURCE_CLASSIC;c->old_bundle=1;c->epoch=7;
    c->global_object_count=200;c->table_capacity=200;c->table_rows=f->table;
    c->rows=f->rows;c->oi_objects=f->oi;c->row_count=1;c->initial_row_count=1;
    c->row_capacity=3;c->inventory_capacity=2;c->inventory_complete=1;c->local_complete=1;
    c->inventory_ids=f->inventory;c->initial_inventory_ids=f->initial_inventory;
    c->catalog_sha256[64]=0;memcpy(c->catalog_sha256,hash,65);
    f->owner[1]=owner_value;f->state[1]=1;
    f->runtime.current_room=9;
    f->inputs=(ObjectInventoryHeadlessInputs){.room_known=1,.ego_owner_known=1,.current_room=9,.ego_owner=2};
    f->bindings=(ObjectContextBindings){.owner=f->owner,.state=f->state,.table_count=200,
      .owner_known=1,.state_known=1,.object_table_known=1,.local_table_known=1,
      .ego_owner_known=1,.ego_owner=2};
    f->rows[0].copy_kind=OBJECT_CONTEXT_LOCAL;f->rows[0].initial_row=1;
    f->rows[0].bytes_available=1;f->rows[0].bytes_owner=1;f->rows[0].source_size=16;
    f->rows[0].object=(OIObject){.id=1,.local_slot=1,.kind=OI_FOREGROUND,
       .local_present=1,.floating=0,.inventory_copy=0,.obcd_known=1};
    f->rows[0].initial_object=f->rows[0].object;
    f->rows[0].source_kind=FULL_RESOURCE_SCUMM_ROOM;f->rows[0].source_id=9;
    f->rows[0].source_view_id=99;f->rows[0].source_generation=3;
    f->rows[0].source_offset=100;f->rows[0].source_local_slot=1;
    f->rows[0].source_version=2;f->rows[0].source_dialect=FULL_RESOURCE_CLASSIC;
    f->rows[0].source_old_bundle=1;memcpy(f->rows[0].source_sha256,hash,65);
    memcpy(f->rows[0].span_sha256,hash,65);
    f->rows[0].bytes=calloc(16,1);f->rows[0].initial_bytes=calloc(16,1);
    assert(f->rows[0].bytes&&f->rows[0].initial_bytes);
    f->rows[0].bytes[7]=1;f->rows[0].bytes[9]=2;
    memcpy(f->rows[0].initial_bytes,f->rows[0].bytes,16);
    f->oi[0]=f->rows[0].object;
    for(unsigned i=0;i<200;i++)f->table[i]=(OITableEntry){.id=(int32_t)i,
      .present=1,.owner_known=1,.state_known=1,.owner=f->owner[i],.state=f->state[i]};
    f->scheduler.slot_capacity=3;
    uint8_t strips[16]={0};strips[1]=1;
    assert(object_inventory_headless_ui_init(&f->ui,7,16,0,10,strips,3,4,5,false,6)==OIHH_READY);
}
static void fixture_free(Fixture *f) {
    object_inventory_headless_ui_free(&f->ui);
    for(unsigned i=0;i<f->ctx.row_count;i++){
        free(f->ctx.rows[i].bytes);free(f->ctx.rows[i].initial_bytes);
    }
    for(unsigned i=f->ctx.initial_row_count;i<f->ctx.row_count;i++){}
}
static ObjectContextCallsite call(unsigned operation,int32_t id,int32_t secondary) {
    ObjectContextCallsite c={.version=2,.dialect=FULL_RESOURCE_CLASSIC,.old_bundle=1,
      .operation=(uint8_t)operation,.resolved_id=id,.resolved_secondary=secondary,
      .view_id=99,.pc=10,.next_pc=12,.slot_generation=5,.object_epoch=7,.slot=0};
    memcpy(c.code_sha256,hash,65);memcpy(c.catalog_sha256,hash,65);return c;
}
static void fixture_version(Fixture *f,uint8_t version) {
    f->ctx.version=version;
    for(uint32_t i=0;i<f->ctx.row_count;i++)f->ctx.rows[i].source_version=version;
}
static ObjectContextCallsite call_version(uint8_t version,unsigned operation,int32_t id,int32_t secondary) {
    ObjectContextCallsite c=call(operation,id,secondary);c.version=version;return c;
}
static void fixture_root_scope(Fixture *f,const ObjectContextCallsite *c) {
    f->inputs.root_scope=(ObjectInventoryRootScopeProof){
      .present=1,.raw_root=1,.no_scheduler=1,.no_root_slots=1,.no_multiglobal=1,
      .scheduling_disabled=1,.zero_script_resources=1,.root_resource_kind=0,
      .root_resource_id=0,.root_view_id=c->view_id,.active_slot=c->slot,
      .active_generation=c->slot_generation};
    memcpy(f->inputs.root_scope.root_resource_sha256,c->code_sha256,65);
    memcpy(f->inputs.root_scope.active_code_sha256,c->code_sha256,65);
}
static void test_owner_nonzero_and_empty_zero(void) {
    Fixture f;fixture_init(&f,15);ObjectContextCallsite c=call(OI_SET_OWNER,1,7);
    ObjectInventoryHeadlessStage s={0};
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_READY);
    assert(object_inventory_headless_apply(&f.ctx,&c,&f.bindings,f.owner,f.state,
      &f.runtime,NULL,&f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_READY);
    assert(f.owner[1]==7&&f.ui.mouse_over_box==-1);
    object_inventory_headless_stage_clear(&s);
    c=call(OI_SET_OWNER,1,0);f.owner[1]=0;f.table[1].owner=0;f.ui.mouse_over_box=3;
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,&f.scheduler,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_READY);
    assert(object_inventory_headless_apply(&f.ctx,&c,&f.bindings,f.owner,f.state,
      &f.runtime,&f.scheduler,&f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_READY);
    assert(f.owner[1]==0&&f.ui.mouse_over_box==-1);
    object_inventory_headless_stage_clear(&s);
    fixture_free(&f);
}
static void test_noop_stage_stale_rejected(void) {
    Fixture f;fixture_init(&f,7);f.ui.mouse_over_box=-1;
    ObjectContextCallsite c=call(OI_SET_OWNER,1,7);ObjectInventoryHeadlessStage s={0};
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_NOOP);
    f.owner[1]=8;
    assert(object_inventory_headless_apply(&f.ctx,&c,&f.bindings,f.owner,f.state,
      &f.runtime,NULL,&f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_STALE);
    object_inventory_headless_stage_clear(&s);
    f.owner[1]=7;
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_NOOP);
    uint64_t object_gen=f.ctx.mutation_generation,ui_gen=f.ui.generation;
    assert(object_inventory_headless_apply(&f.ctx,&c,&f.bindings,f.owner,f.state,
      &f.runtime,NULL,&f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_NOOP);
    assert(f.ctx.mutation_generation==object_gen&&f.ui.generation==ui_gen);
    object_inventory_headless_stage_clear(&s);
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_NOOP);
    c.resolved_secondary=8;
    assert(object_inventory_headless_apply(&f.ctx,&c,&f.bindings,f.owner,f.state,
      &f.runtime,NULL,&f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_STALE);
    object_inventory_headless_stage_clear(&s);fixture_free(&f);
}
static void test_owner_zero_requires_global_proof(void) {
    Fixture f;fixture_init(&f,15);f.scheduler.slots[1].status=SCUMM_SLOT_RUNNABLE;
    f.scheduler.slots[1].scope=SCUMM_SCOPE_OBJECT;ObjectContextCallsite c=call(OI_SET_OWNER,1,0);
    ObjectInventoryHeadlessStage s={0};
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,&f.scheduler,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_PENDING_SOURCE_HOOK);
    assert(s.object_stage.result.needs==OI_NEED_GAME_HOOK);
    object_inventory_headless_stage_clear(&s);fixture_free(&f);
}
static void test_owner_zero_isolated_root_scope_proof(void) {
    Fixture f;fixture_init(&f,15);ObjectContextCallsite c=call(OI_SET_OWNER,1,0);c.slot_generation=0;
    ObjectInventoryHeadlessStage s={0};
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_PENDING_CONTEXT);
    assert(s.object_stage.result.needs==OI_NEED_EXECUTION_SCOPE);
    object_inventory_headless_stage_clear(&s);

    fixture_root_scope(&f,&c);
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_READY);
    assert(s.used_root_scope_proof==1);
    assert(object_inventory_headless_apply(&f.ctx,&c,&f.bindings,f.owner,f.state,
      &f.runtime,NULL,&f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_READY);
    assert(f.owner[1]==0);object_inventory_headless_stage_clear(&s);

    f.owner[1]=15;f.table[1].owner=15;
    fixture_root_scope(&f,&c);f.inputs.root_scope.no_multiglobal=0;
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_PENDING_CONTEXT);
    assert(s.object_stage.result.needs==OI_NEED_EXECUTION_SCOPE);
    object_inventory_headless_stage_clear(&s);

    fixture_root_scope(&f,&c);
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_READY);
    f.inputs.root_scope.root_view_id++;
    assert(object_inventory_headless_apply(&f.ctx,&c,&f.bindings,f.owner,f.state,
      &f.runtime,NULL,&f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_STALE);
    assert(f.owner[1]==15);object_inventory_headless_stage_clear(&s);

    fixture_root_scope(&f,&c);
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_READY);
    assert(object_inventory_headless_apply(&f.ctx,&c,&f.bindings,f.owner,f.state,
      &f.runtime,&f.scheduler,&f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_STALE);
    assert(f.owner[1]==15);object_inventory_headless_stage_clear(&s);

    fixture_root_scope(&f,&c);f.scheduler.slots[1].status=SCUMM_SLOT_RUNNABLE;
    f.scheduler.slots[1].scope=SCUMM_SCOPE_OBJECT;
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,&f.scheduler,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_PENDING_SOURCE_HOOK);
    assert(s.object_stage.result.needs==OI_NEED_GAME_HOOK);
    assert(s.used_root_scope_proof==0);object_inventory_headless_stage_clear(&s);
    fixture_free(&f);
}
static void test_owner_zero_source_precedes_ui_gate(void) {
    Fixture f;fixture_init(&f,7);f.inventory[0]=1;f.ctx.inventory_count=1;
    f.ctx.row_count=f.ctx.initial_row_count=2;f.ctx.row_capacity=4;
    f.rows[1]=f.rows[0];f.rows[1].bytes=calloc(16,1);f.rows[1].initial_bytes=calloc(16,1);
    assert(f.rows[1].bytes&&f.rows[1].initial_bytes);f.rows[1].bytes_owner=1;
    memcpy(f.rows[1].bytes,f.rows[0].bytes,16);memcpy(f.rows[1].initial_bytes,f.rows[0].initial_bytes,16);
    f.rows[1].copy_kind=OBJECT_CONTEXT_INVENTORY;f.rows[1].object.inventory_copy=true;
    f.rows[1].object.local_present=false;f.rows[1].object.local_slot=0;
    f.rows[1].object.inventory_slot=0;f.rows[1].initial_object=f.rows[1].object;f.oi[1]=f.rows[1].object;
    ObjectContextCallsite c=call(OI_SET_OWNER,1,0);ObjectInventoryHeadlessStage s={0};
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
      &f.game,&f.inputs,NULL,validate,&f,&s)==OIHH_PENDING_SOURCE_HOOK);
    assert(s.object_stage.result.needs==OI_NEED_GAME_HOOK);
    object_inventory_headless_stage_clear(&s);fixture_free(&f);

    fixture_init(&f,15);f.rows[0].object.floating=true;f.rows[0].initial_object.floating=true;
    f.oi[0].floating=true;
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
      &f.game,&f.inputs,NULL,validate,&f,&s)==OIHH_PENDING_SOURCE_HOOK);
    assert(s.object_stage.result.needs==OI_NEED_GAME_HOOK);
    object_inventory_headless_stage_clear(&s);fixture_free(&f);

    fixture_init(&f,15);f.scheduler.slots[1].status=SCUMM_SLOT_RUNNABLE;
    f.scheduler.slots[1].scope=SCUMM_SCOPE_OBJECT;
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,&f.scheduler,
      &f.game,&f.inputs,NULL,validate,&f,&s)==OIHH_PENDING_SOURCE_HOOK);
    assert(s.object_stage.result.needs==OI_NEED_GAME_HOOK);
    object_inventory_headless_stage_clear(&s);fixture_free(&f);

    fixture_init(&f,15);
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,&f.scheduler,
      &f.game,&f.inputs,NULL,validate,&f,&s)==OIHH_PENDING_CONTEXT);
    assert(s.object_stage.result.needs==OI_NEED_UI_CONTEXT);
    object_inventory_headless_stage_clear(&s);fixture_free(&f);

    fixture_init(&f,15);f.ctx.local_complete=0;
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_PENDING_CONTEXT);
    assert(s.object_stage.result.needs==OI_NEED_LOCAL_TABLE);
    object_inventory_headless_stage_clear(&s);fixture_free(&f);

    fixture_init(&f,15);f.inputs.room_known=0;f.inputs.current_room=-1;
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_PENDING_CONTEXT);
    assert(s.object_stage.result.needs==OI_NEED_ROOM_CONTEXT);
    object_inventory_headless_stage_clear(&s);fixture_free(&f);
}
static void test_owner_zero_empty_complete_local_table_needs_no_room(void) {
    Fixture f;fixture_init(&f,15);f.ctx.row_count=0;f.ctx.local_complete=1;
    f.bindings.local_table_known=1;f.inputs.room_known=0;f.inputs.current_room=-1;
    ObjectContextCallsite c=call(OI_SET_OWNER,1,0);ObjectInventoryHeadlessStage s={0};
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,&f.scheduler,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_READY);
    assert(object_inventory_headless_apply(&f.ctx,&c,&f.bindings,f.owner,f.state,
      &f.runtime,&f.scheduler,&f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_READY);
    assert(f.owner[1]==0);
    object_inventory_headless_stage_clear(&s);fixture_free(&f);
}
static void test_owner_zero_inventory_and_floating_boundaries(void) {
    Fixture f;fixture_init(&f,7);f.inventory[0]=1;f.ctx.inventory_count=1;
    f.ctx.row_count=f.ctx.initial_row_count=2;f.ctx.row_capacity=4;
    f.rows[1]=f.rows[0];f.rows[1].bytes=calloc(16,1);f.rows[1].initial_bytes=calloc(16,1);
    assert(f.rows[1].bytes&&f.rows[1].initial_bytes);f.rows[1].bytes_owner=1;
    memcpy(f.rows[1].bytes,f.rows[0].bytes,16);memcpy(f.rows[1].initial_bytes,f.rows[0].initial_bytes,16);
    f.rows[1].copy_kind=OBJECT_CONTEXT_INVENTORY;f.rows[1].object.inventory_copy=true;
    f.rows[1].object.local_present=false;f.rows[1].object.local_slot=0;
    f.rows[1].object.inventory_slot=0;f.rows[1].initial_object=f.rows[1].object;
    f.oi[1]=f.rows[1].object;
    ObjectContextCallsite c=call(OI_SET_OWNER,1,0);ObjectInventoryHeadlessStage s={0};
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,&f.scheduler,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_PENDING_SOURCE_HOOK);
    assert(s.object_stage.result.needs==OI_NEED_GAME_HOOK);
    object_inventory_headless_stage_clear(&s);fixture_free(&f);
    fixture_init(&f,15);f.rows[0].object.floating=true;f.rows[0].initial_object.floating=true;
    f.oi[0].floating=true;c=call(OI_SET_OWNER,1,0);
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,&f.scheduler,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_PENDING_SOURCE_HOOK);
    object_inventory_headless_stage_clear(&s);fixture_free(&f);
}
static void test_pickup_dirty_copy_and_state(void) {
    Fixture f;fixture_init(&f,15);
    /* The source directory order, physical local order and object-index order
     * intentionally differ: source-local 1 is slot 2, dirty geometry is slot
     * 1, and getObjectIndex selects slot 3. */
    f.ctx.row_count=f.ctx.initial_row_count=3;f.ctx.row_capacity=5;
    for(unsigned i=1;i<3;i++){
        ObjectContextEntry *dst=&f.rows[i],*src=&f.rows[0];*dst=*src;
        dst->bytes=calloc(16,1);dst->initial_bytes=calloc(16,1);assert(dst->bytes&&dst->initial_bytes);
        dst->bytes_owner=1;dst->initial_row=1;dst->object.local_slot=(uint16_t)(i+1);
        dst->initial_object=dst->object;dst->source_offset=100u+i*20u;
        dst->source_local_slot=(uint16_t)(i==1?1:2);dst->bytes[5]=(uint8_t)(0x11u*(i+1));
        dst->initial_bytes[5]=dst->bytes[5];dst->bytes[7]=(uint8_t)(i==1?5:8);
        dst->initial_bytes[7]=dst->bytes[7];dst->bytes[9]=1;dst->initial_bytes[9]=1;
        f.oi[i]=dst->object;
    }
    f.rows[0].source_local_slot=3;f.rows[0].bytes[5]=0x11;f.rows[0].initial_bytes[5]=0x11;
    f.oi[0]=f.rows[0].object;
    ObjectContextCallsite c=call(OI_PICKUP,1,0);
    ObjectInventoryHeadlessStage s={0};
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,&f.scheduler,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_READY);
    assert(s.object_stage.result.local_slot==3&&s.source_local_slot==1);
    assert(s.dirty_strip_events==2&&s.object_draw_queue_count_after==0&&
      s.object_redraw_count_after==5&&s.object_strip_redraw_count_after==7);
    assert(object_inventory_headless_apply(&f.ctx,&c,&f.bindings,f.owner,f.state,
      &f.runtime,&f.scheduler,&f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_READY);
    assert(f.owner[1]==2&&f.state[1]==0x0b&&f.inventory[0]==1&&
      f.ctx.inventory_count==1&&f.ctx.row_count==4&&f.rows[3].bytes[5]==0x22);
    assert(f.ui.dirty_strips[1]&&f.ui.dirty_strips[2]&&!f.ui.dirty_strips[8]&&f.ui.object_draw_queue_count==0&&
      f.ui.object_redraw_count==5&&f.ui.object_strip_redraw_count==7&&
      f.ui.background_needs_redraw&&f.ui.mouse_over_box==-1);
    object_inventory_headless_stage_clear(&s);fixture_free(&f);
}
static void test_v1_owner_width_and_pickup_ego_order(void) {
    Fixture f;fixture_init(&f,15);fixture_version(&f,1);
    ObjectInventoryHeadlessStage s={0};
    ObjectContextCallsite c=call_version(1,OI_SET_OWNER,1,7);
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_READY);
    assert(object_inventory_headless_apply(&f.ctx,&c,&f.bindings,f.owner,f.state,
      &f.runtime,NULL,&f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_READY);
    assert(f.owner[1]==7);object_inventory_headless_stage_clear(&s);
    const int32_t invalid_owner[]={-1,256,257};
    for(unsigned i=0;i<sizeof invalid_owner/sizeof invalid_owner[0];i++){
        c=call_version(1,OI_SET_OWNER,1,invalid_owner[i]);
        assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
          &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_INVALID);
        assert(f.owner[1]==7);object_inventory_headless_stage_clear(&s);
    }
    c=call_version(1,OI_PICKUP,1,0);f.inputs.ego_owner=2;f.inputs.ego_owner_known=1;
    fixture_free(&f);fixture_init(&f,15);fixture_version(&f,1);
    c=call_version(1,OI_PICKUP,1,0);f.inputs.ego_owner=2;f.inputs.ego_owner_known=1;
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_READY);
    assert(object_inventory_headless_apply(&f.ctx,&c,&f.bindings,f.owner,f.state,
      &f.runtime,NULL,&f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_READY);
    assert(f.owner[1]==2&&f.state[1]==0x0b&&f.inventory[0]==1);
    object_inventory_headless_stage_clear(&s);fixture_free(&f);

    /* getObjectIndex returns before owner/state, room, UI or EGO are read when
     * a positive ID has no local slot. Preserve that no-op ordering. */
    fixture_init(&f,15);fixture_version(&f,1);f.bindings.owner_known=0;
    f.bindings.state_known=0;f.bindings.object_table_known=0;f.bindings.local_table_known=1;
    c=call_version(1,OI_PICKUP,257,0);
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,NULL,NULL,
      NULL,NULL,NULL,validate,&f,&s)==OIHH_NOOP);
    assert(object_inventory_headless_apply(&f.ctx,&c,&f.bindings,f.owner,f.state,
      NULL,NULL,NULL,NULL,NULL,validate,&f,&s)==OIHH_NOOP);
    assert(f.owner[1]==15&&f.inventory[0]==0&&f.ui.mouse_over_box==6);
    object_inventory_headless_stage_clear(&s);fixture_free(&f);

    /* A genuinely zero-sized global object table permits null owner/state
     * arrays on the same early absent-local no-op path. */
    fixture_init(&f,15);fixture_version(&f,1);f.ctx.global_object_count=0;
    f.ctx.table_capacity=0;f.ctx.table_rows=NULL;f.bindings.owner=NULL;
    f.bindings.state=NULL;f.bindings.table_count=0;f.bindings.owner_known=0;
    f.bindings.state_known=0;f.bindings.object_table_known=0;
    c=call_version(1,OI_PICKUP,257,0);
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,NULL,NULL,
      NULL,NULL,NULL,validate,&f,&s)==OIHH_NOOP);
    assert(object_inventory_headless_apply(&f.ctx,&c,&f.bindings,NULL,NULL,
      NULL,NULL,NULL,NULL,NULL,validate,&f,&s)==OIHH_NOOP);
    object_inventory_headless_stage_clear(&s);fixture_free(&f);

    fixture_init(&f,15);fixture_version(&f,1);c=call_version(1,OI_PICKUP,1,0);
    const int32_t invalid_ego[]={-1,256,257};
    for(unsigned i=0;i<sizeof invalid_ego/sizeof invalid_ego[0];i++){
        f.inputs.ego_owner_known=1;f.inputs.ego_owner=invalid_ego[i];
        assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
          &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_INVALID);
        assert(f.owner[1]==15&&f.state[1]==1&&f.inventory[0]==0);
        object_inventory_headless_stage_clear(&s);
    }
    fixture_free(&f);
}
static void test_ui_epoch_is_independent_and_revalidated(void) {
    Fixture f;fixture_init(&f,15);fixture_version(&f,1);f.ui.epoch=1;
    ObjectContextCallsite c=call_version(1,OI_PICKUP,1,0);
    ObjectInventoryHeadlessStage s={0};
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_READY);
    assert(s.epoch==7&&s.ui_epoch==1);
    f.ui.epoch=2;
    assert(object_inventory_headless_apply(&f.ctx,&c,&f.bindings,f.owner,f.state,
      &f.runtime,NULL,&f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_STALE);
    object_inventory_headless_stage_clear(&s);
    f.ui.epoch=1;
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_READY);
    assert(object_inventory_headless_apply(&f.ctx,&c,&f.bindings,f.owner,f.state,
      &f.runtime,NULL,&f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_READY);
    object_inventory_headless_stage_clear(&s);fixture_free(&f);
}
static void test_active_inventory_blocks(void) {
    Fixture f;fixture_init(&f,15);f.runtime.user_state=0x40;
    ObjectContextCallsite c=call(OI_PICKUP,1,0);ObjectInventoryHeadlessStage s={0};
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,&f.scheduler,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_PENDING_SOURCE_HOOK);
    assert(s.object_stage.result.needs==OI_NEED_UI_HOOK);
    object_inventory_headless_stage_clear(&s);fixture_free(&f);
}
static void test_pickup_source_precedes_ego_and_active_ui(void) {
    Fixture f;fixture_init(&f,15);f.inputs.ego_owner_known=1;f.inputs.ego_owner=-1;
    f.rows[0].source_id=8;
    ObjectContextCallsite c=call(OI_PICKUP,1,0);ObjectInventoryHeadlessStage s={0};
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_PENDING_CONTEXT);
    assert(s.object_stage.result.needs==OI_NEED_ROOM_CONTEXT);
    assert(f.owner[1]==15&&f.inventory[0]==0);
    object_inventory_headless_stage_clear(&s);fixture_free(&f);

    fixture_init(&f,15);f.inputs.ego_owner_known=1;f.inputs.ego_owner=-1;
    f.rows[0].bytes_available=0;f.oi[0].obcd_known=0;
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_PENDING_CONTEXT);
    assert(s.object_stage.result.needs==OI_NEED_OBCD);
    assert(f.owner[1]==15&&f.inventory[0]==0);
    object_inventory_headless_stage_clear(&s);fixture_free(&f);

    fixture_init(&f,15);f.inputs.ego_owner_known=1;f.inputs.ego_owner=-1;
    f.runtime.user_state=0x40;
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_INVALID);
    assert(f.owner[1]==15&&f.inventory[0]==0);
    object_inventory_headless_stage_clear(&s);fixture_free(&f);

    fixture_init(&f,15);f.inputs.ego_owner_known=1;f.inputs.ego_owner=-1;
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
      &f.game,&f.inputs,NULL,validate,&f,&s)==OIHH_PENDING_CONTEXT);
    assert(s.object_stage.result.needs==OI_NEED_UI_CONTEXT);
    object_inventory_headless_stage_clear(&s);fixture_free(&f);

    fixture_init(&f,15);f.runtime.user_state=0x40;
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_PENDING_SOURCE_HOOK);
    assert(s.object_stage.result.needs==OI_NEED_UI_HOOK);
    object_inventory_headless_stage_clear(&s);fixture_free(&f);

    fixture_init(&f,15);
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,NULL,NULL,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_PENDING_CONTEXT);
    assert(f.owner[1]==15&&f.inventory[0]==0);
    object_inventory_headless_stage_clear(&s);fixture_free(&f);

    fixture_init(&f,15);f.rows[0].object.id=182;f.rows[0].initial_object.id=182;
    f.oi[0].id=182;f.owner[182]=15;f.table[182].owner=15;
    f.inputs.ego_owner_known=1;f.inputs.ego_owner=-1;c=call(OI_PICKUP,182,0);
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_INVALID);
    assert(f.owner[182]==15&&f.inventory[0]==0);
    object_inventory_headless_stage_clear(&s);fixture_free(&f);
}
static void test_game_counter_wrap(void) {
    Fixture f;fixture_init(&f,15);
    f.ui.object_redraw_count=UINT32_MAX;f.ui.object_strip_redraw_count=UINT32_MAX;
    ObjectContextCallsite c=call(OI_PICKUP,1,0);ObjectInventoryHeadlessStage s={0};
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_READY);
    assert(s.object_redraw_count_after==0&&s.object_strip_redraw_count_after==1);
    assert(object_inventory_headless_apply(&f.ctx,&c,&f.bindings,f.owner,f.state,
      &f.runtime,NULL,&f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_READY);
    assert(f.ui.object_redraw_count==0&&f.ui.object_strip_redraw_count==1);
    object_inventory_headless_stage_clear(&s);fixture_free(&f);
}
static void test_maniac_state_side_effect_gate(void) {
    Fixture f;fixture_init(&f,15);f.rows[0].object.id=182;f.rows[0].initial_object.id=182;
    f.oi[0].id=182;f.rows[0].bytes[7]=1;f.rows[0].bytes[9]=1;
    f.rows[0].initial_bytes[7]=1;f.rows[0].initial_bytes[9]=1;
    f.owner[182]=15;f.state[182]=0;f.table[182].owner=15;f.table[182].state=0;
    ObjectContextCallsite c=call(OI_PICKUP,182,0);ObjectInventoryHeadlessStage s={0};
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_PENDING_CONTEXT);
    assert(s.object_stage.result.needs==OI_NEED_GAME_HOOK);
    object_inventory_headless_stage_clear(&s);
    f.game.copy_protection_known=1;f.game.copy_protection_disabled=0;
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_READY);
    object_inventory_headless_stage_clear(&s);
    f.game.copy_protection_known=0;
    f.game.game_identity_known=1;f.game.maniac_game=1;
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_PENDING_CONTEXT);
    object_inventory_headless_stage_clear(&s);
    f.game.copy_protection_known=1;f.game.copy_protection_disabled=1;
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_PENDING_SOURCE_HOOK);
    object_inventory_headless_stage_clear(&s);
    f.game.copy_protection_disabled=0;
    assert(object_inventory_headless_stage(&f.ctx,&c,&f.bindings,&f.runtime,NULL,
      &f.game,&f.inputs,&f.ui,validate,&f,&s)==OIHH_READY);
    object_inventory_headless_stage_clear(&s);fixture_free(&f);
}
int main(void) {
    test_owner_nonzero_and_empty_zero();test_noop_stage_stale_rejected();
    test_owner_zero_requires_global_proof();test_owner_zero_isolated_root_scope_proof();
    test_owner_zero_source_precedes_ui_gate();
    test_owner_zero_empty_complete_local_table_needs_no_room();
    test_owner_zero_inventory_and_floating_boundaries();
    test_pickup_dirty_copy_and_state();test_active_inventory_blocks();
    test_pickup_source_precedes_ego_and_active_ui();
    test_maniac_state_side_effect_gate();test_game_counter_wrap();
    test_v1_owner_width_and_pickup_ego_order();
    test_ui_epoch_is_independent_and_revalidated();
    puts("object inventory headless assertions passed");return 0;
}
