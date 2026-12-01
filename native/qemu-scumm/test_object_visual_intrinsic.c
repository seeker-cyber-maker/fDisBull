/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "object_visual_intrinsic.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define ROOM_SIZE 160u
#define ROOM_VIEW UINT64_C(0x100000123)
#define ROOM_GENERATION UINT64_C(17)
#define CTX_EPOCH UINT64_C(9)
#define RES_EPOCH UINT64_C(4)
#define UI_EPOCH UINT64_C(31)
#define ROOM_ID 7

typedef struct Fixture {
    uint8_t room[ROOM_SIZE];
    uint8_t local_bytes[3][14], initial_bytes[3][14];
    ObjectContextEntry rows[3];
    ObjectContextRuntime object_context;
    FullResourceEntry resource_entry;
    FullResourceRuntime resources;
    uint8_t owners[4], states[4];
    ObjectLogicEntry logic_entries[3];
    ObjectLogicCatalog logic_catalog;
    ObjectContextBindings bindings;
    uint8_t dirty[40];
    ScummUIContext ui;
    ScummCameraContext camera;
    ObjectVisualIntrinsicRequest request;
    ObjectContextCallsite callsite;
    uint32_t verify_calls, validate_calls;
} Fixture;

static void fill_hex(char out[65], char ch)
{
    memset(out, ch, 64);
    out[64] = '\0';
}

static bool verify_bytes(const uint8_t *bytes, uint32_t size,
                         const char *expected, void *opaque)
{
    Fixture *f = opaque;
    f->verify_calls++;
    if (bytes == f->room && size == ROOM_SIZE)
        return !strcmp(expected, "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa");
    if (bytes >= f->room && bytes <= f->room + ROOM_SIZE &&
        size <= (uint32_t)(f->room + ROOM_SIZE - bytes))
        return !strcmp(expected, "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb");
    return false;
}

static bool validate_callsite(const ObjectContextCallsite *c,
                              ObjectVisualIntrinsicOperation operation,
                              void *opaque)
{
    Fixture *f = opaque;
    f->validate_calls++;
    return c && c->version == 2 && c->dialect == FULL_RESOURCE_CLASSIC &&
        c->old_bundle == 1 && c->resolved_id == f->request.object_id &&
        c->pc == 4 && c->next_pc == 6 && c->slot == 0 &&
        c->slot_generation == 0 && c->object_epoch == CTX_EPOCH &&
        operation == f->request.operation;
}

static void put_object_bytes(uint8_t *out, uint8_t x, uint8_t width)
{
    memset(out, 0, 14);
    out[7] = x;      /* GF_OLD_BUNDLE source pointer normalization. */
    out[9] = width;
}

static void init_row(Fixture *f, unsigned i, int id, uint16_t slot,
                     uint32_t offset, uint8_t x, uint8_t width)
{
    ObjectContextEntry *row = &f->rows[i];
    put_object_bytes(f->room + offset, x, width);
    memcpy(f->local_bytes[i], f->room + offset, 14);
    memcpy(f->initial_bytes[i], f->room + offset, 14);
    memset(row, 0, sizeof *row);
    row->object = (OIObject){.id=id,.local_slot=slot,.kind=OI_FOREGROUND,
        .local_present=true,.obcd_known=true};
    row->initial_object = row->object;
    row->copy_kind = OBJECT_CONTEXT_LOCAL;
    row->bytes_available = row->bytes_owner = row->initial_row = 1;
    row->source_kind = FULL_RESOURCE_ROOM;
    row->source_id = ROOM_ID;
    row->source_view_id = ROOM_VIEW;
    row->source_generation = ROOM_GENERATION;
    row->source_size = 14;
    row->source_offset = offset;
    row->source_local_slot = slot;
    row->source_version = 2;
    row->source_dialect = FULL_RESOURCE_CLASSIC;
    row->source_old_bundle = 1;
    fill_hex(row->source_sha256, 'a');
    fill_hex(row->span_sha256, 'b');
    row->bytes = f->local_bytes[i];
    row->initial_bytes = f->initial_bytes[i];
}

static void fixture_init(Fixture *f)
{
    memset(f, 0, sizeof *f);
    init_row(f, 0, 1, 1, 32, 8, 6);
    init_row(f, 1, 2, 2, 64, 12, 2);
    init_row(f, 2, 1, 3, 96, 20, 3);

    f->object_context = (ObjectContextRuntime){
        .version=2,.dialect=FULL_RESOURCE_CLASSIC,.old_bundle=1,
        .local_complete=1,.epoch=CTX_EPOCH,.mutation_generation=5,
        .global_object_count=4,.row_count=3,.initial_row_count=3,.row_capacity=3,
        .rows=f->rows};
    fill_hex(f->object_context.catalog_sha256, 'c');

    memset(f->resource_entry.identity.sha256, 0xaa,
           sizeof f->resource_entry.identity.sha256);
    f->resource_entry = (FullResourceEntry){
        .kind=FULL_RESOURCE_ROOM,.id=ROOM_ID,
        .identity={.view_id=ROOM_VIEW,.generation=ROOM_GENERATION},
        .backing=FULL_RESOURCE_BACKING_AVAILABLE,.resident=1,
        .bytes=f->room,.size=ROOM_SIZE,.initial_resident=1};
    memset(f->resource_entry.identity.sha256, 0xaa,
           sizeof f->resource_entry.identity.sha256);
    f->resources = (FullResourceRuntime){
        .catalog={.entries=&f->resource_entry,.entry_count=1,.reset_epoch=RES_EPOCH},
        .version=2,.dialect=FULL_RESOURCE_CLASSIC,.reset_epoch=RES_EPOCH,
        .initialized=true};

    f->states[1] = 0x10;
    f->owners[1] = 7;
    f->logic_entries[0] = (ObjectLogicEntry){
        .logical_id=1,.table_index=1,.kind=OBJECT_LOGIC_FOREGROUND,.has_table=true};
    f->logic_entries[1] = (ObjectLogicEntry){
        .logical_id=2,.table_index=2,.kind=OBJECT_LOGIC_FOREGROUND,.has_table=true};
    f->logic_entries[2] = (ObjectLogicEntry){
        .logical_id=3,.table_index=3,.kind=OBJECT_LOGIC_FOREGROUND,.has_table=true};
    f->logic_catalog = (ObjectLogicCatalog){.entries=f->logic_entries,.count=3};
    f->bindings = (ObjectContextBindings){
        .owner=f->owners,.state=f->states,.table_count=4,
        .owner_known=1,.state_known=1,.object_table_known=1};

    f->ui.classic_hidden_profile = true;
    f->ui.ui = (ObjectInventoryHeadlessUI){
        .initialized=1,.strip_count=40,.screen_start_strip=10,.screen_end_strip=17,
        .dirty_strips=f->dirty,.object_draw_queue_count=3,
        .object_redraw_count=10,.object_strip_redraw_count=20,
        .epoch=UI_EPOCH,.generation=0};
    f->camera.current.screen_start_strip = 10;
    f->camera.current.generation = 6;
    f->camera.reset_epoch = UI_EPOCH;
    f->camera.profile = (ScummCameraProfile){
        .room_known=true,.strip_count_known=true,.room_id=ROOM_ID,
        .strip_count=8,.room_generation=88};

    f->callsite = (ObjectContextCallsite){
        .version=2,.dialect=FULL_RESOURCE_CLASSIC,.old_bundle=1,
        .operation=0x71,.resolved_id=1,.resolved_secondary=0,
        .view_id=257,.pc=4,.next_pc=6,.slot_generation=0,
        .object_epoch=CTX_EPOCH,.slot=0};
    fill_hex(f->callsite.code_sha256, 'd');
    memcpy(f->callsite.catalog_sha256,f->object_context.catalog_sha256,65);
    f->request = (ObjectVisualIntrinsicRequest){
        .operation=OBJECT_VISUAL_INTRINSIC_ON,.object_id=1,
        .copy_protection_known=1,.copy_protection_disabled=0,
        .current_room_known=1,.current_room=ROOM_ID,.actor_room_generation=88,
        .callsite=f->callsite,.object_context=&f->object_context,
        .object_bindings=&f->bindings,
        .object_catalog=&f->logic_catalog,
        .object_tables={.owner=f->owners,.state=f->states,.count=4},
        .resources=&f->resources,.ui_context=&f->ui,.camera_context=&f->camera,
        .verify_bytes=verify_bytes,.verify_opaque=f,
        .validate_callsite=validate_callsite,.validate_opaque=f};
}

static void fixture_clear(Fixture *f)
{
    (void)f;
}

static void test_dirty_first_match_and_wrap(void)
{
    Fixture f; ObjectVisualIntrinsicStage s;
    fixture_init(&f);
    f.dirty[10] = 1; /* already dirty still counts as a visited strip */
    f.ui.ui.object_redraw_count = UINT32_MAX;
    f.ui.ui.object_strip_redraw_count = UINT32_MAX - 1;
    f.ui.ui.object_draw_queue_count = 4;
    assert(object_visual_intrinsic_stage(&f.request,&s)==OBJECT_VISUAL_INTRINSIC_READY);
    assert(s.matched_local_row && s.local_row_index==0 && s.local_slot==1);
    assert(s.geometry_x_strip==8 && s.geometry_width_strips==6);
    assert(s.object_redraw_after==0);
    assert(s.object_strip_redraw_after==2); /* strips 10..13: +4 modulo 2^32 */
    assert(s.dirty_strips_after[10] && s.dirty_strips_after[11] &&
           s.dirty_strips_after[12] && s.dirty_strips_after[13]);
    assert(s.background_after==1 && s.object_draw_queue_after==0);
    assert(f.states[1]==0x10 && f.ui.ui.object_redraw_count==UINT32_MAX &&
           f.ui.ui.object_draw_queue_count==4 && f.object_context.mutation_generation==5);
    assert(object_visual_intrinsic_apply(&f.request,&s)==OBJECT_VISUAL_INTRINSIC_READY);
    assert(f.states[1]==0x18 && f.ui.ui.object_redraw_count==0);
    assert(f.ui.ui.object_strip_redraw_count==2 && f.ui.ui.object_draw_queue_count==0);
    assert(f.ui.ui.background_needs_redraw==1 && f.object_context.mutation_generation==6);
    assert(f.ui.ui.generation==1);
    assert(object_visual_intrinsic_apply(&f.request,&s)==OBJECT_VISUAL_INTRINSIC_INVALID);
    assert(f.ui.ui.generation==1 && f.object_context.mutation_generation==6);
    object_visual_intrinsic_stage_clear(&s); fixture_clear(&f);
}

static void test_unchanged_width_zero_still_marks(void)
{
    Fixture f; ObjectVisualIntrinsicStage s;
    fixture_init(&f);
    f.request.operation=OBJECT_VISUAL_INTRINSIC_ON;
    f.states[1]|=8;
    put_object_bytes(f.room+32, 12, 0);
    memcpy(f.local_bytes[0],f.room+32,14);
    memcpy(f.initial_bytes[0],f.room+32,14);
    f.ui.ui.object_draw_queue_count=2;
    assert(object_visual_intrinsic_stage(&f.request,&s)==OBJECT_VISUAL_INTRINSIC_READY);
    assert(!s.state_would_change && s.object_redraw_after==11);
    assert(s.object_strip_redraw_after==20 && s.background_after==1);
    assert(f.states[1]==0x18 && f.ui.ui.object_redraw_count==10 &&
           f.ui.ui.object_draw_queue_count==2);
    assert(object_visual_intrinsic_apply(&f.request,&s)==OBJECT_VISUAL_INTRINSIC_READY);
    assert(f.states[1]==0x18 && f.ui.ui.object_redraw_count==11);
    assert(f.ui.ui.object_strip_redraw_count==20 && f.ui.ui.object_draw_queue_count==0);
    assert(f.ui.ui.background_needs_redraw==1);
    object_visual_intrinsic_stage_clear(&s); fixture_clear(&f);
}

static void test_positive_no_match_only_redraws(void)
{
    Fixture f; ObjectVisualIntrinsicStage s;
    fixture_init(&f); f.request.object_id=3; f.callsite.resolved_id=3;
    f.request.callsite=f.callsite;
    memset(f.callsite.code_sha256,'d',64); f.callsite.code_sha256[64]=0;
    f.request.callsite=f.callsite;
    assert(object_visual_intrinsic_stage(&f.request,&s)==OBJECT_VISUAL_INTRINSIC_READY);
    assert(!s.matched_local_row && s.object_redraw_after==11);
    assert(s.object_strip_redraw_after==20 && s.background_after==0);
    assert(s.object_draw_queue_after==0);
    assert(f.states[3]==0 && f.ui.ui.object_redraw_count==10 &&
           f.ui.ui.object_draw_queue_count==3);
    assert(object_visual_intrinsic_apply(&f.request,&s)==OBJECT_VISUAL_INTRINSIC_READY);
    assert(f.states[3]==8 && f.ui.ui.object_redraw_count==11);
    assert(f.ui.ui.object_strip_redraw_count==20 && !f.ui.ui.background_needs_redraw);
    object_visual_intrinsic_stage_clear(&s); fixture_clear(&f);
}

static void test_matched_but_outside_view_still_marks_background(void)
{
    Fixture f; ObjectVisualIntrinsicStage s;
    fixture_init(&f);
    put_object_bytes(f.room+64, 30, 3);
    memcpy(f.local_bytes[1],f.room+64,14);
    memcpy(f.initial_bytes[1],f.room+64,14);
    f.request.object_id=2; f.callsite.resolved_id=2; f.request.callsite=f.callsite;
    assert(object_visual_intrinsic_stage(&f.request,&s)==OBJECT_VISUAL_INTRINSIC_READY);
    assert(s.matched_local_row && s.object_strip_redraw_after==20);
    assert(s.background_after==1 && !memcmp(s.dirty_strips_before,s.dirty_strips_after,40));
    assert(object_visual_intrinsic_apply(&f.request,&s)==OBJECT_VISUAL_INTRINSIC_READY);
    assert(f.ui.ui.background_needs_redraw==1 && f.ui.ui.object_strip_redraw_count==20);
    object_visual_intrinsic_stage_clear(&s); fixture_clear(&f);
}

static void test_zero_requires_empty_slot_geometry(void)
{
    Fixture f; ObjectVisualIntrinsicStage s;
    fixture_init(&f); f.request.object_id=0; f.callsite.resolved_id=0;
    f.request.callsite=f.callsite;
    assert(object_visual_intrinsic_stage(&f.request,&s)==OBJECT_VISUAL_INTRINSIC_NEEDS_CONTEXT);
    assert(s.needs==OBJECT_VISUAL_NEED_EMPTY_SLOT_GEOMETRY);
    assert(f.states[0]==0 && f.ui.ui.object_redraw_count==10 && f.object_context.mutation_generation==5);
    fixture_clear(&f);
}

static void test_stale_and_bad_context_are_atomic(void)
{
    Fixture f; ObjectVisualIntrinsicStage s;
    fixture_init(&f);
    assert(object_visual_intrinsic_stage(&f.request,&s)==OBJECT_VISUAL_INTRINSIC_READY);
    f.ui.ui.dirty_strips[10]=1; /* stale before the first live write */
    assert(object_visual_intrinsic_apply(&f.request,&s)==OBJECT_VISUAL_INTRINSIC_STALE);
    assert(f.states[1]==0x10 && f.ui.ui.object_redraw_count==10);
    object_visual_intrinsic_stage_clear(&s);

    fixture_clear(&f); fixture_init(&f);
    f.camera.profile.room_generation++;
    assert(object_visual_intrinsic_stage(&f.request,&s)==OBJECT_VISUAL_INTRINSIC_NEEDS_CONTEXT);
    assert(s.needs==OBJECT_VISUAL_NEED_VIEWPORT);
    assert(f.states[1]==0x10 && f.ui.ui.object_redraw_count==10);
    fixture_clear(&f);

    fixture_init(&f);
    f.rows[0].bytes[7]++; /* disagrees with immutable room source */
    assert(object_visual_intrinsic_stage(&f.request,&s)==OBJECT_VISUAL_INTRINSIC_NEEDS_CONTEXT);
    assert(s.needs==OBJECT_VISUAL_NEED_LOCAL_WINDOW);
    assert(f.states[1]==0x10 && f.ui.ui.object_redraw_count==10);
    fixture_clear(&f);

    fixture_init(&f);
    f.object_context.mutation_generation=UINT64_MAX;
    assert(object_visual_intrinsic_stage(&f.request,&s)==OBJECT_VISUAL_INTRINSIC_CAPACITY);
    assert(f.states[1]==0x10 && f.ui.ui.generation==0 && f.ui.ui.object_redraw_count==10);
    fixture_clear(&f);

    fixture_init(&f);
    f.ui.ui.generation=UINT64_MAX;
    assert(object_visual_intrinsic_stage(&f.request,&s)==OBJECT_VISUAL_INTRINSIC_CAPACITY);
    assert(f.states[1]==0x10 && f.ui.ui.object_redraw_count==10 &&
           f.ui.ui.object_draw_queue_count==3);
    fixture_clear(&f);

    fixture_init(&f);
    f.dirty[11] = 2;
    assert(object_visual_intrinsic_stage(&f.request,&s)==OBJECT_VISUAL_INTRINSIC_INVALID);
    assert(s.needs==0 && f.states[1]==0x10 && f.ui.ui.object_redraw_count==10);
    fixture_clear(&f);
}

static void test_dirty_leaf_generation_preflight(void)
{
    Fixture f; uint8_t after[40]; ObjectVisualDirtyDelta delta;
    fixture_init(&f);
    memset(after,0x5a,sizeof after);
    f.ui.ui.generation=UINT64_MAX;
    assert(object_visual_dirty_plan(&f.ui.ui,false,0,0,after,sizeof after,&delta)==
           OBJECT_VISUAL_DIRTY_CAPACITY);
    for (size_t i=0;i<sizeof after;i++) assert(after[i]==0x5a);
    assert(f.ui.ui.object_redraw_count==10 && f.ui.ui.object_draw_queue_count==3);
    fixture_clear(&f);
}

int main(void)
{
    test_dirty_first_match_and_wrap();
    test_unchanged_width_zero_still_marks();
    test_positive_no_match_only_redraws();
    test_matched_but_outside_view_still_marks_background();
    test_zero_requires_empty_slot_geometry();
    test_stale_and_bad_context_are_atomic();
    test_dirty_leaf_generation_preflight();
    puts("object visual intrinsic: 6 test groups passed");
    return 0;
}
