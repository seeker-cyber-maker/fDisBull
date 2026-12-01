/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "object_inventory_headless.h"
#include "object_visual_dirty.h"
#include <limits.h>
#include <stdlib.h>
#include <string.h>

#define USERSTATE_IFACE_INVENTORY 0x40u

static bool live_slots_all_global(const ScummScheduler *s) {
    if(!s || !s->slot_capacity || s->slot_capacity>SCUMM_SCHED_MAX_SLOTS) return false;
    for(uint32_t i=0;i<s->slot_capacity;i++) {
        const ScummSchedSlot *slot=&s->slots[i];
        if(slot->status!=SCUMM_SLOT_FREE && slot->status!=SCUMM_SLOT_STOPPED &&
           slot->scope!=SCUMM_SCOPE_GLOBAL) return false;
    }
    return true;
}
static void free_stage_entry(ObjectContextEntry *e) {
    if(!e)return;
    free(e->initial_bytes);free(e->bytes);memset(e,0,sizeof *e);
}
static bool callsite_equal(const ObjectContextCallsite *a,const ObjectContextCallsite *b) {
    return a&&b&&a->version==b->version&&a->dialect==b->dialect&&
        a->old_bundle==b->old_bundle&&a->operation==b->operation&&
        a->resolved_id==b->resolved_id&&a->resolved_secondary==b->resolved_secondary&&
        a->view_id==b->view_id&&a->pc==b->pc&&a->next_pc==b->next_pc&&
        a->slot_generation==b->slot_generation&&a->object_epoch==b->object_epoch&&
        a->slot==b->slot&&!memcmp(a->code_sha256,b->code_sha256,65)&&
        !memcmp(a->catalog_sha256,b->catalog_sha256,65);
}
static bool sha256_valid(const char value[OBJECT_CONTEXT_SHA256_HEX]) {
    if(!value||value[64])return false;
    for(unsigned i=0;i<64;i++)
        if(!((value[i]>='0'&&value[i]<='9')||(value[i]>='a'&&value[i]<='f')))return false;
    return true;
}
static bool root_scope_proof_valid(const ObjectInventoryRootScopeProof *p,
    const ObjectContextCallsite *c) {
    return p&&c&&p->present==1&&p->raw_root==1&&p->no_scheduler==1&&
        p->no_root_slots==1&&p->no_multiglobal==1&&p->scheduling_disabled==1&&
        p->zero_script_resources==1&&p->root_resource_kind==0&&p->root_resource_id==0&&
        p->root_view_id!=0&&p->root_view_id==c->view_id&&p->active_slot==0&&
        p->active_generation==0&&c->slot==0&&c->slot_generation==0&&
        sha256_valid(p->root_resource_sha256)&&sha256_valid(p->active_code_sha256)&&
        !memcmp(p->active_code_sha256,c->code_sha256,OBJECT_CONTEXT_SHA256_HEX)&&
        !memcmp(p->root_resource_sha256,c->code_sha256,OBJECT_CONTEXT_SHA256_HEX);
}
static bool root_scope_proof_equal(const ObjectInventoryRootScopeProof *a,
    const ObjectInventoryRootScopeProof *b) {
    return a&&b&&a->present==b->present&&a->raw_root==b->raw_root&&
        a->no_scheduler==b->no_scheduler&&a->no_root_slots==b->no_root_slots&&
        a->no_multiglobal==b->no_multiglobal&&a->scheduling_disabled==b->scheduling_disabled&&
        a->zero_script_resources==b->zero_script_resources&&
        a->root_resource_kind==b->root_resource_kind&&a->root_resource_id==b->root_resource_id&&
        a->root_view_id==b->root_view_id&&
        !memcmp(a->root_resource_sha256,b->root_resource_sha256,OBJECT_CONTEXT_SHA256_HEX)&&
        a->active_slot==b->active_slot&&a->active_generation==b->active_generation&&
        !memcmp(a->active_code_sha256,b->active_code_sha256,OBJECT_CONTEXT_SHA256_HEX);
}
ObjectInventoryHeadlessStatus object_inventory_headless_ui_init(
    ObjectInventoryHeadlessUI *u,uint64_t epoch,uint16_t count,uint16_t start,
    uint16_t end,const uint8_t *initial,uint32_t queue,uint32_t redraw,
    uint32_t strip_redraw,bool background,int32_t mouse) {
    if(!u||u->initialized||!count||start>end||end>=count||!initial)return OIHH_INVALID;
    uint8_t *a=malloc(count),*b=malloc(count);if(!a||!b){free(a);free(b);return OIHH_CAPACITY;}
    for(uint16_t i=0;i<count;i++)if(initial[i]>1){free(a);free(b);return OIHH_INVALID;}
    memcpy(a,initial,count);memcpy(b,initial,count);memset(u,0,sizeof *u);
    u->initialized=1;u->epoch=epoch;u->strip_count=count;u->screen_start_strip=start;
    u->screen_end_strip=end;u->dirty_strips=a;u->initial_dirty_strips=b;
    u->object_draw_queue_count=u->initial_draw_queue_count=queue;
    u->object_redraw_count=u->initial_object_redraw_count=redraw;
    u->object_strip_redraw_count=u->initial_object_strip_redraw_count=strip_redraw;
    u->background_needs_redraw=u->initial_background_needs_redraw=background;
    u->mouse_over_box=u->initial_mouse_over_box=mouse;return OIHH_READY;
}
void object_inventory_headless_ui_free(ObjectInventoryHeadlessUI *u) {
    if(u){free(u->dirty_strips);free(u->initial_dirty_strips);memset(u,0,sizeof *u);}
}
ObjectInventoryHeadlessStatus object_inventory_headless_ui_reset(
    ObjectInventoryHeadlessUI *u,uint64_t expected,uint64_t next) {
    if(!u||!u->initialized||u->epoch!=expected)return OIHH_STALE;
    if(next<=expected||expected==UINT64_MAX||u->generation==UINT64_MAX)return OIHH_INVALID;
    memcpy(u->dirty_strips,u->initial_dirty_strips,u->strip_count);
    u->object_draw_queue_count=u->initial_draw_queue_count;
    u->object_redraw_count=u->initial_object_redraw_count;
    u->object_strip_redraw_count=u->initial_object_strip_redraw_count;
    u->background_needs_redraw=u->initial_background_needs_redraw;
    u->mouse_over_box=u->initial_mouse_over_box;u->epoch=next;u->generation++;
    return OIHH_READY;
}
static ObjectContextEntry *first_room_directory_row(ObjectContextRuntime *c,int32_t id) {
    ObjectContextEntry *best=NULL;
    for(uint32_t i=0;i<c->row_count;i++){
        ObjectContextEntry *e=&c->rows[i];
        if(e->copy_kind!=OBJECT_CONTEXT_LOCAL||!e->object.local_present||e->object.id!=id)continue;
        if(!best||e->source_local_slot<best->source_local_slot)best=e;
    }
    return best;
}
static ObjectContextEntry *first_physical_local_row(ObjectContextRuntime *c,int32_t id) {
    ObjectContextEntry *best=NULL;
    for(uint32_t i=0;i<c->row_count;i++){
        ObjectContextEntry *e=&c->rows[i];
        if(e->copy_kind!=OBJECT_CONTEXT_LOCAL||!e->object.local_present||
           !e->object.local_slot||e->object.id!=id)continue;
        if(!best||e->object.local_slot<best->object.local_slot)best=e;
    }
    return best;
}
static ObjectInventoryHeadlessStatus preflight_pickup_source(
    ObjectContextRuntime *context,int32_t id,const ObjectInventoryHeadlessInputs *inputs,
    const ObjectInventoryHeadlessUI *ui,ObjectContextEntry **copy_out,
    ObjectContextEntry **dirty_out,uint32_t *needs_out) {
    if(needs_out)*needs_out=0;
    ObjectContextEntry *copy=first_room_directory_row(context,id);
    ObjectContextEntry *dirty=first_physical_local_row(context,id);
    if(!copy||!dirty||!copy->bytes_available||!dirty->bytes_available||
       copy->source_old_bundle!=1||dirty->source_old_bundle!=1||
       copy->source_size<14||dirty->source_size<14){
        if(needs_out)*needs_out=OI_NEED_OBCD;
        return OIHH_PENDING_CONTEXT;
    }
    if(!context->local_complete){
        if(needs_out)*needs_out=OI_NEED_LOCAL_TABLE;
        return OIHH_PENDING_CONTEXT;
    }
    if(!inputs||!inputs->room_known||inputs->current_room<=0||inputs->current_room>255||
       copy->source_id!=inputs->current_room||dirty->source_id!=inputs->current_room){
        if(needs_out)*needs_out=OI_NEED_ROOM_CONTEXT;
        return OIHH_PENDING_CONTEXT;
    }
    if(!ui||!ui->initialized){if(needs_out)*needs_out=OI_NEED_UI_CONTEXT;return OIHH_PENDING_CONTEXT;}
    uint32_t x=dirty->bytes[7],width=dirty->bytes[9],hi=x+width;
    if(hi<x)return OIHH_INVALID;
    uint32_t lo=x>ui->screen_start_strip?x:ui->screen_start_strip;
    uint32_t screen_hi=(uint32_t)ui->screen_end_strip+1u;
    if(hi>screen_hi)hi=screen_hi;
    if(lo>screen_hi)lo=screen_hi;
    if(hi<lo)hi=lo;
    if(hi>ui->strip_count||lo>ui->strip_count)return OIHH_PENDING_CONTEXT;
    if(copy_out)*copy_out=copy;
    if(dirty_out)*dirty_out=dirty;
    return OIHH_READY;
}
static ObjectInventoryHeadlessStatus preflight_pickup_game(
    const ObjectInventoryGameProfile *game,int32_t id) {
    if(id!=182&&id!=193)return OIHH_READY;
    if(!game||!game->copy_protection_known)return OIHH_PENDING_CONTEXT;
    if(game->copy_protection_disabled){
        if(!game->game_identity_known)return OIHH_PENDING_CONTEXT;
        if(game->maniac_game)return OIHH_PENDING_SOURCE_HOOK;
    }
    return OIHH_READY;
}
static bool source_profile_supported(const ObjectContextRuntime *c,
    const ObjectContextCallsite *q,const ObjectInventoryGameProfile *g) {
    return c&&q&&(!g||(g->game_identity_known<=1&&g->maniac_game<=1&&
        g->copy_protection_known<=1&&g->copy_protection_disabled<=1))&&
        (c->version==1||c->version==2)&&q->version==c->version&&c->dialect==FULL_RESOURCE_CLASSIC&&
        q->dialect==FULL_RESOURCE_CLASSIC&&c->old_bundle==1&&q->old_bundle==1;
}
static ObjectInventoryHeadlessStatus ui_redraw_ready(const ScummRuntime *runtime,
    const ObjectInventoryHeadlessUI *ui) {
    if(!runtime||!ui||!ui->initialized)return OIHH_PENDING_CONTEXT;
    if(runtime->user_state&USERSTATE_IFACE_INVENTORY)return OIHH_PENDING_SOURCE_HOOK;
    return OIHH_READY;
}
static ObjectInventoryHeadlessStatus stage_dirty(ObjectContextRuntime *c,
    const ObjectInventoryHeadlessUI *ui,ObjectInventoryHeadlessStage *s,
    ObjectContextEntry *dirty_e,ObjectContextEntry *copy_e) {
    if(!dirty_e||!dirty_e->bytes_available||dirty_e->source_old_bundle!=1||dirty_e->source_size<10||
       !copy_e||!copy_e->bytes_available||copy_e->source_old_bundle!=1)
        return OIHH_PENDING_CONTEXT;
    if(ui->generation==UINT64_MAX)return OIHH_CAPACITY;
    s->dirty_strip_count=ui->strip_count;
    s->dirty_strips_before=malloc(ui->strip_count);
    s->dirty_strips_after=malloc(ui->strip_count);
    if(!s->dirty_strips_before||!s->dirty_strips_after)return OIHH_CAPACITY;
    memcpy(s->dirty_strips_before,ui->dirty_strips,ui->strip_count);
    ObjectVisualDirtyDelta dirty;
    ObjectVisualDirtyStatus dirty_status=object_visual_dirty_plan(ui,true,dirty_e->bytes[7],dirty_e->bytes[9],s->dirty_strips_after,ui->strip_count,&dirty);
    if(dirty_status==OBJECT_VISUAL_DIRTY_CAPACITY)return OIHH_CAPACITY;
    if(dirty_status==OBJECT_VISUAL_DIRTY_INVALID)return OIHH_INVALID;
    if(dirty_status!=OBJECT_VISUAL_DIRTY_READY)return OIHH_PENDING_CONTEXT;
    s->dirty_strip_events=dirty.object_strip_redraw_after-dirty.object_strip_redraw_before;
    if(s->object_stage.inventory_copy_slot>=c->inventory_capacity||
       c->row_count>=c->row_capacity||c->inventory_ids[s->object_stage.inventory_copy_slot]!=0)
        return OIHH_CAPACITY;
    if(s->object_stage.inventory_copy_size!=copy_e->source_size){
        uint8_t *resized=malloc(copy_e->source_size);
        if(!resized)return OIHH_CAPACITY;
        free(s->object_stage.inventory_copy);s->object_stage.inventory_copy=resized;
        s->object_stage.inventory_copy_size=copy_e->source_size;
    }
    s->source_bytes_before=malloc(copy_e->source_size);
    if(!s->source_bytes_before)return OIHH_CAPACITY;
    memcpy(s->source_bytes_before,copy_e->bytes,copy_e->source_size);s->source_size=copy_e->source_size;
    s->source_offset=copy_e->source_offset;s->source_kind=copy_e->source_kind;s->source_id=copy_e->source_id;
    s->source_local_slot=copy_e->source_local_slot;s->source_view_id=copy_e->source_view_id;
    s->source_generation=copy_e->source_generation;s->source_version=copy_e->source_version;
    s->source_dialect=copy_e->source_dialect;s->source_old_bundle=copy_e->source_old_bundle;
    memcpy(s->source_sha256,copy_e->source_sha256,65);memcpy(s->source_span_sha256,copy_e->span_sha256,65);
    s->dirty_source_row_index=(uint32_t)(dirty_e-c->rows);s->dirty_source_size=dirty_e->source_size;
    s->dirty_source_bytes_before=malloc(dirty_e->source_size);
    if(!s->dirty_source_bytes_before)return OIHH_CAPACITY;
    memcpy(s->dirty_source_bytes_before,dirty_e->bytes,dirty_e->source_size);
    /* addObjectToInventory copies the first room-directory OBCD, while
     * getObjectIndex may have selected a later local slot. Bind the copy and
     * its typed source provenance to the first directory occurrence. */
    memcpy(s->object_stage.inventory_copy,copy_e->bytes,copy_e->source_size);
    for(uint32_t i=0;i<s->object_stage.change_count;i++){
        ObjectContextChange *change=&s->object_stage.changes[i];
        if(change->field!=OBJECT_CONTEXT_INVENTORY_ID&&
           change->field!=OBJECT_CONTEXT_OBCD_COPY_SHA256)continue;
        change->source_kind=copy_e->source_kind;change->source_local_slot=copy_e->source_local_slot;
        change->source_version=copy_e->source_version;change->source_dialect=copy_e->source_dialect;
        change->source_old_bundle=copy_e->source_old_bundle;change->source_id=copy_e->source_id;
        change->source_view_id=copy_e->source_view_id;change->source_generation=copy_e->source_generation;
        change->source_offset=copy_e->source_offset;change->source_size=copy_e->source_size;
        memcpy(change->source_sha256,copy_e->source_sha256,65);
        if(change->field==OBJECT_CONTEXT_OBCD_COPY_SHA256)change->after=copy_e->source_size;
    }
    ObjectContextEntry *copy=&s->inventory_entry;
    *copy=*copy_e;copy->copy_kind=OBJECT_CONTEXT_INVENTORY;copy->initial_row=0;
    copy->object.inventory_copy=true;copy->object.local_present=false;copy->object.floating=false;
    copy->object.inventory_slot=s->object_stage.inventory_copy_slot;
    copy->object.local_slot=s->object_stage.inventory_copy_slot;
    copy->bytes=malloc(copy_e->source_size);copy->initial_bytes=malloc(copy_e->source_size);
    if(!copy->bytes||!copy->initial_bytes){free_stage_entry(copy);return OIHH_CAPACITY;}
    memcpy(copy->bytes,s->object_stage.inventory_copy,copy_e->source_size);
    memcpy(copy->initial_bytes,s->object_stage.inventory_copy,copy_e->source_size);copy->bytes_owner=1;
    s->has_inventory_entry=1;s->inventory_slot=s->object_stage.inventory_copy_slot;
    s->object_draw_queue_count_after=dirty.object_draw_queue_after;
    s->object_draw_queue_count_before=dirty.object_draw_queue_before;
    s->object_redraw_count_after=dirty.object_redraw_after;
    s->object_redraw_count_before=dirty.object_redraw_before;
    s->object_strip_redraw_count_after=dirty.object_strip_redraw_after;
    s->object_strip_redraw_count_before=dirty.object_strip_redraw_before;
    s->background_needs_redraw_before=dirty.background_before;
    s->background_needs_redraw_after=dirty.background_after;s->mouse_over_after=-1;
    return OIHH_READY;
}
ObjectInventoryHeadlessStatus object_inventory_headless_stage(
    ObjectContextRuntime *context,const ObjectContextCallsite *callsite,
    const ObjectContextBindings *bindings,const ScummRuntime *runtime,
    const ScummScheduler *scheduler,const ObjectInventoryGameProfile *game,
    const ObjectInventoryHeadlessInputs *inputs,const ObjectInventoryHeadlessUI *ui,ObjectContextValidateCallsite validate,
    void *opaque,ObjectInventoryHeadlessStage *s) {
    if(!s)return OIHH_INVALID;memset(s,0,sizeof *s);
    bool pickup=callsite&&callsite->operation==OI_PICKUP;
    bool set_owner=callsite&&callsite->operation==OI_SET_OWNER;
    if(!source_profile_supported(context,callsite,game)||!validate||
       (!pickup&&!set_owner)||
       !bindings||(context->table_capacity&&(!bindings->owner||!bindings->state))||
       bindings->table_count!=context->table_capacity||
       (set_owner&&(!bindings->owner_known||!bindings->state_known||!bindings->object_table_known))||
       (inputs&&(inputs->room_known>1||inputs->ego_owner_known>1)))
        return s->status=OIHH_PENDING_CONTEXT;
    s->epoch=context->epoch;s->context_generation=context->mutation_generation;
    s->ui_epoch=ui?ui->epoch:0;s->ui_generation=ui?ui->generation:0;s->operation=callsite->operation;
    if(inputs){s->current_room=inputs->room_known?inputs->current_room:-1;
      s->room_known=inputs->room_known;s->ego_owner_known=inputs->ego_owner_known;
      s->ego_owner_value=inputs->ego_owner_known?inputs->ego_owner:0;}
    if(runtime)s->user_state_before=runtime->user_state;
    s->object_id=callsite->resolved_id;
    ObjectContextBindings staged_bindings=*bindings;
    if(callsite->operation==OI_PICKUP) staged_bindings.ego_owner_known=0;
    ObjectContextStatus cs=object_context_stage(context,callsite,&staged_bindings,validate,opaque,&s->object_stage);
    if(cs==OBJECT_CONTEXT_NEEDS_CONTEXT&&callsite->operation==OI_PICKUP&&
       (s->object_stage.result.needs&OI_NEED_EGO)){
        ObjectContextEntry *copy=NULL,*dirty=NULL;
        uint32_t pending_needs=0;
        ObjectInventoryHeadlessStatus pre=preflight_pickup_source(context,
            s->object_stage.result.object_id,inputs,ui,&copy,&dirty,&pending_needs);
        if(pre!=OIHH_READY){s->object_stage.result.needs=pending_needs;return s->status=pre;}
        if(!inputs||!inputs->ego_owner_known)return s->status=OIHH_PENDING_CONTEXT;
        if(inputs->ego_owner<0||inputs->ego_owner>255)return s->status=OIHH_INVALID;
        pre=preflight_pickup_game(game,s->object_stage.result.object_id);
        if(pre!=OIHH_READY){s->object_stage.result.needs=OI_NEED_GAME_HOOK;return s->status=pre;}
        object_context_stage_clear(&s->object_stage);
        staged_bindings.ego_owner_known=1;staged_bindings.ego_owner=(uint8_t)inputs->ego_owner;
        cs=object_context_stage(context,callsite,&staged_bindings,validate,opaque,&s->object_stage);
    }
    if(cs!=OBJECT_CONTEXT_HOOKS_PENDING&&cs!=OBJECT_CONTEXT_OK){
        s->status=cs==OBJECT_CONTEXT_CAPACITY?OIHH_CAPACITY:cs==OBJECT_CONTEXT_STALE?OIHH_STALE:
            cs==OBJECT_CONTEXT_INVALID?OIHH_INVALID:OIHH_PENDING_CONTEXT;return s->status;
    }
    s->object_id=s->object_stage.result.object_id;
    if(callsite->operation==OI_PICKUP&&s->object_stage.result.status==OI_UNCHANGED){
        s->no_change=1;s->status=OIHH_NOOP;return s->status;
    }
    if(!bindings->owner_known||!bindings->state_known||!bindings->object_table_known)
        return s->status=OIHH_PENDING_CONTEXT;
    s->table_index=(uint32_t)(s->object_id&0xffff);
    if(s->table_index>=bindings->table_count){s->status=OIHH_INVALID;return s->status;}
    s->owner_before=bindings->owner[s->table_index];s->owner_after=s->object_stage.result.owner_after;
    s->state_before=bindings->state[s->table_index];s->state_after=s->object_stage.result.state_after;
    if(set_owner && (callsite->resolved_secondary<0||callsite->resolved_secondary>255))
        return s->status=OIHH_INVALID;
    /* Source order: setOwnerOf clears the old inventory/script/floating
     * ownership before runInventoryScript reaches its UI dependency. */
    if(set_owner && callsite->resolved_secondary==0){
        if(s->object_stage.result.remove_inventory_entry||s->object_stage.result.nuke_floating_object)
            {s->object_stage.result.needs=OI_NEED_GAME_HOOK;return s->status=OIHH_PENDING_SOURCE_HOOK;}
        if(s->object_stage.result.owner_before==0x0f){
            if(!context->local_complete){s->object_stage.result.needs=OI_NEED_LOCAL_TABLE;return s->status=OIHH_PENDING_CONTEXT;}
            for(uint32_t i=0;i<context->row_count;i++)
                if(context->rows[i].copy_kind==OBJECT_CONTEXT_LOCAL){
                    if(!inputs||!inputs->room_known||inputs->current_room<=0||inputs->current_room>255)
                        {s->object_stage.result.needs=OI_NEED_ROOM_CONTEXT;return s->status=OIHH_PENDING_CONTEXT;}
                    if(context->rows[i].source_id!=inputs->current_room)
                        {s->object_stage.result.needs=OI_NEED_ROOM_CONTEXT;return s->status=OIHH_PENDING_CONTEXT;}
                    if(context->rows[i].object.id==s->object_id&&context->rows[i].object.floating)
                        {s->object_stage.result.needs=OI_NEED_GAME_HOOK;return s->status=OIHH_PENDING_SOURCE_HOOK;}
                }
        }
        /* A supplied scheduler is authoritative and always wins. A mixed or
         * incomplete live scheduler cannot be replaced by the root proof. */
        if(scheduler){
            if(!live_slots_all_global(scheduler))
                {s->object_stage.result.needs=OI_NEED_GAME_HOOK;return s->status=OIHH_PENDING_SOURCE_HOOK;}
        }else if(!inputs||!root_scope_proof_valid(&inputs->root_scope,callsite)){
            s->object_stage.result.needs=OI_NEED_EXECUTION_SCOPE;
            return s->status=OIHH_PENDING_CONTEXT;
        }else{
            s->used_root_scope_proof=1;s->root_scope_before=inputs->root_scope;
        }
    }
    if((set_owner&&(!runtime||!ui||!ui->initialized))||
       (pickup&&(!inputs||!ui||!ui->initialized))||(inputs&&
       (inputs->room_known>1||inputs->ego_owner_known>1))){
        s->object_stage.result.needs=OI_NEED_UI_CONTEXT;
        return s->status=OIHH_PENDING_CONTEXT;
    }
    if(pickup&&(!game||!inputs))return s->status=OIHH_PENDING_CONTEXT;
    s->ui_epoch=ui->epoch;s->ui_generation=ui->generation;
    s->current_room=inputs&&inputs->room_known?inputs->current_room:-1;
    s->room_known=inputs?inputs->room_known:0;s->ego_owner_known=inputs?inputs->ego_owner_known:0;
    s->ego_owner_value=inputs&&inputs->ego_owner_known?inputs->ego_owner:0;
    if(runtime)s->user_state_before=runtime->user_state;
    s->mouse_over_before=ui->mouse_over_box;s->mouse_over_after=-1;
    s->object_draw_queue_count_after=ui->object_draw_queue_count;
    s->object_draw_queue_count_before=ui->object_draw_queue_count;
    s->object_redraw_count_after=ui->object_redraw_count;
    s->object_redraw_count_before=ui->object_redraw_count;
    s->object_strip_redraw_count_after=ui->object_strip_redraw_count;
    s->object_strip_redraw_count_before=ui->object_strip_redraw_count;
    s->background_needs_redraw_after=ui->background_needs_redraw;
    s->background_needs_redraw_before=ui->background_needs_redraw;
    if(callsite->operation==OI_SET_OWNER){
        ObjectInventoryHeadlessStatus us=ui_redraw_ready(runtime,ui);
        if(us!=OIHH_READY){s->object_stage.result.needs=us==OIHH_PENDING_SOURCE_HOOK?OI_NEED_UI_HOOK:OI_NEED_UI_CONTEXT;return s->status=us;}
        s->no_change=s->owner_before==s->owner_after;
        s->status=s->no_change&&s->mouse_over_before==-1?OIHH_NOOP:OIHH_READY;
        return s->status;
    }
    if(callsite->operation!=OI_PICKUP)return s->status=OIHH_INVALID;
    if(callsite->resolved_id<=0||callsite->resolved_id>65535||
       !inputs->room_known||inputs->current_room<=0||inputs->current_room>255)
        return s->status=OIHH_PENDING_CONTEXT;
    if(context->dialect!=FULL_RESOURCE_CLASSIC)return s->status=OIHH_PENDING_SOURCE_HOOK;
    ObjectContextEntry *copy_e=first_room_directory_row(context,s->object_stage.result.object_id);
    ObjectContextEntry *dirty_e=first_physical_local_row(context,s->object_stage.result.object_id);
    if(!copy_e||!dirty_e||copy_e->source_id!=inputs->current_room||
       dirty_e->source_id!=inputs->current_room)return s->status=OIHH_PENDING_CONTEXT;
    s->source_row_index=copy_e?(uint32_t)(copy_e-context->rows):UINT32_MAX;
    ObjectInventoryHeadlessStatus ds=stage_dirty(context,ui,s,dirty_e,copy_e);
    if(ds!=OIHH_READY)return s->status=ds;
    ds=preflight_pickup_game(game,s->object_stage.result.object_id);
    if(ds!=OIHH_READY)return s->status=ds;
    if(ui_redraw_ready(runtime,ui)!=OIHH_READY){
        bool blocked=runtime&&(runtime->user_state&USERSTATE_IFACE_INVENTORY);
        s->object_stage.result.needs=blocked?OI_NEED_UI_HOOK:OI_NEED_UI_CONTEXT;
        return s->status=blocked?OIHH_PENDING_SOURCE_HOOK:OIHH_PENDING_CONTEXT;
    }
    s->owner_after=s->object_stage.result.owner_after;s->state_after=s->object_stage.result.state_after;
    s->owner_before=bindings->owner[s->table_index];s->state_before=bindings->state[s->table_index];
    s->status=OIHH_READY;return s->status;
}
ObjectInventoryHeadlessStatus object_inventory_headless_apply(
    ObjectContextRuntime *context,const ObjectContextCallsite *callsite,
    const ObjectContextBindings *bindings,uint8_t *owner,uint8_t *state,
    ScummRuntime *runtime,
    const ScummScheduler *scheduler,const ObjectInventoryGameProfile *game,
    const ObjectInventoryHeadlessInputs *inputs,ObjectInventoryHeadlessUI *ui,ObjectContextValidateCallsite validate,
    void *opaque,ObjectInventoryHeadlessStage *s) {
    if(!context||!callsite||!bindings||!s||!validate)
        return OIHH_INVALID;
    if((s->status!=OIHH_READY&&s->status!=OIHH_NOOP)||s->epoch!=context->epoch||
       s->context_generation!=context->mutation_generation||
       !callsite_equal(callsite,&s->object_stage.callsite)||
       !validate(&s->object_stage.callsite,opaque)||
       bindings->table_count!=context->table_capacity||
       (context->table_capacity&&(!owner||!state||!bindings->owner||!bindings->state))||
       owner!=bindings->owner||state!=bindings->state)return OIHH_STALE;
    if(s->status==OIHH_NOOP&&callsite->operation==OI_PICKUP){
        ObjectContextBindings current=*bindings;current.ego_owner_known=0;
        ObjectContextStage check={0};
        ObjectContextStatus cs=object_context_stage(context,callsite,&current,validate,opaque,&check);
        bool same=cs==OBJECT_CONTEXT_OK&&check.result.status==OI_UNCHANGED&&
            check.result.object_id==s->object_stage.result.object_id&&
            check.result.location==s->object_stage.result.location;
        object_context_stage_clear(&check);
        return same?OIHH_NOOP:OIHH_STALE;
    }
    if(!runtime||!game||!inputs||!ui)return OIHH_INVALID;
    if(s->ui_epoch!=ui->epoch||s->ui_generation!=ui->generation||
       ui->mouse_over_box!=s->mouse_over_before||
       ui->object_draw_queue_count!=s->object_draw_queue_count_before||
       ui->object_redraw_count!=s->object_redraw_count_before||
       ui->object_strip_redraw_count!=s->object_strip_redraw_count_before||
       ui->background_needs_redraw!=s->background_needs_redraw_before||
       inputs->room_known!=s->room_known||inputs->ego_owner_known!=s->ego_owner_known||
       (inputs->room_known&&inputs->current_room!=s->current_room)||
       (inputs->ego_owner_known&&inputs->ego_owner!=s->ego_owner_value)||
       runtime->user_state!=s->user_state_before||
       (runtime->user_state&USERSTATE_IFACE_INVENTORY))return OIHH_STALE;
    if(callsite->operation==OI_SET_OWNER&&callsite->resolved_secondary==0){
        if(s->used_root_scope_proof){
            if(scheduler||!root_scope_proof_valid(&inputs->root_scope,callsite)||
               !root_scope_proof_equal(&inputs->root_scope,&s->root_scope_before))return OIHH_STALE;
        }else if(!scheduler||!live_slots_all_global(scheduler))return OIHH_STALE;
    }
    if(!bindings->owner_known||!bindings->state_known||!bindings->object_table_known||
       s->table_index>=bindings->table_count||
       owner[s->table_index]!=s->owner_before||state[s->table_index]!=s->state_before)return OIHH_STALE;
    if(s->status==OIHH_NOOP){
        return OIHH_NOOP;
    }
    if(context->mutation_generation==UINT64_MAX||ui->generation==UINT64_MAX)return OIHH_CAPACITY;
    if(callsite->operation==OI_SET_OWNER){
        owner[s->table_index]=(uint8_t)s->owner_after;
        ui->mouse_over_box=-1;
    } else if(callsite->operation==OI_PICKUP){
        if(!s->has_inventory_entry||s->source_row_index>=context->row_count||
           context->row_count>=context->row_capacity||s->inventory_slot>=context->inventory_capacity||
           context->inventory_ids[s->inventory_slot]!=0||!s->dirty_strips_before||!s->dirty_strips_after||
           memcmp(ui->dirty_strips,s->dirty_strips_before,ui->strip_count)||
           !validate(&s->object_stage.callsite,opaque))return OIHH_STALE;
        ObjectContextEntry *source=&context->rows[s->source_row_index];
        ObjectContextEntry *dirty_source=s->dirty_source_row_index<context->row_count?
            &context->rows[s->dirty_source_row_index]:NULL;
        if(source->copy_kind!=OBJECT_CONTEXT_LOCAL||!source->bytes_available||
           source->source_kind!=s->source_kind||source->source_id!=s->source_id||
           source->source_view_id!=s->source_view_id||source->source_generation!=s->source_generation||
           source->source_offset!=s->source_offset||source->source_size!=s->source_size||
           source->source_local_slot!=s->source_local_slot||source->source_version!=s->source_version||
           source->source_dialect!=s->source_dialect||source->source_old_bundle!=s->source_old_bundle||
           memcmp(source->source_sha256,s->source_sha256,65)||
           memcmp(source->span_sha256,s->source_span_sha256,65)||
           memcmp(source->bytes,s->source_bytes_before,s->source_size)||
           !dirty_source||dirty_source->copy_kind!=OBJECT_CONTEXT_LOCAL||
           !dirty_source->bytes_available||dirty_source->source_size!=s->dirty_source_size||
           memcmp(dirty_source->bytes,s->dirty_source_bytes_before,s->dirty_source_size))return OIHH_STALE;
        context->inventory_ids[s->inventory_slot]=s->object_id;context->inventory_count++;
        context->rows[context->row_count++]=s->inventory_entry;memset(&s->inventory_entry,0,sizeof s->inventory_entry);
        s->has_inventory_entry=0;owner[s->table_index]=(uint8_t)s->owner_after;
        state[s->table_index]=(uint8_t)s->state_after;
        memcpy(ui->dirty_strips,s->dirty_strips_after,ui->strip_count);
        ui->object_draw_queue_count=s->object_draw_queue_count_after;
        ui->object_redraw_count=s->object_redraw_count_after;
        ui->object_strip_redraw_count=s->object_strip_redraw_count_after;
        ui->background_needs_redraw=s->background_needs_redraw_after;ui->mouse_over_box=-1;
    } else return OIHH_INVALID;
    context->mutation_generation++;ui->generation++;
    return OIHH_READY;
}
void object_inventory_headless_stage_clear(ObjectInventoryHeadlessStage *s) {
    if(!s)return;object_context_stage_clear(&s->object_stage);
    free(s->dirty_strips_before);free(s->dirty_strips_after);
    free(s->source_bytes_before);
    free(s->dirty_source_bytes_before);
    if(s->has_inventory_entry)free_stage_entry(&s->inventory_entry);
    memset(s,0,sizeof *s);
}
