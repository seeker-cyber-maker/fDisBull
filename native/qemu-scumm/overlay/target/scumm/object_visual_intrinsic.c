/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "object_visual_intrinsic.h"
#include <stdlib.h>
#include <string.h>

#define INTRINSIC_BIT 8u

typedef struct RoomScan {
    ObjectVisualIntrinsicStatus status;
    uint32_t needs, anchor, match, row_count;
    const FullResourceEntry *resource;
} RoomScan;

static bool valid_sha(const char value[OBJECT_CONTEXT_SHA256_HEX])
{
    if (!value || value[64]) return false;
    for (unsigned i = 0; i < 64; ++i)
        if (!((value[i] >= '0' && value[i] <= '9') ||
              (value[i] >= 'a' && value[i] <= 'f')))
            return false;
    return true;
}

static void digest_hex(const uint8_t digest[32], char out[65])
{
    static const char digits[] = "0123456789abcdef";
    for (unsigned i = 0; i < 32; ++i) {
        out[2 * i] = digits[digest[i] >> 4];
        out[2 * i + 1] = digits[digest[i] & 15];
    }
    out[64] = '\0';
}

static bool source_entry_matches(const ObjectContextEntry *row,
    const FullResourceEntry *resource, const ObjectVisualIntrinsicRequest *r)
{
    char room_hash[65];
    if (!row || !resource || !r->verify_bytes || !resource->resident ||
        resource->kind != FULL_RESOURCE_ROOM || resource->id != r->current_room ||
        resource->backing != FULL_RESOURCE_BACKING_AVAILABLE || !resource->bytes ||
        !row->bytes_available || !row->bytes || !row->initial_bytes ||
        row->source_kind != FULL_RESOURCE_ROOM || row->source_id != r->current_room ||
        (row->source_version != 2 && row->source_version != 1) ||
        row->source_version != r->callsite.version ||
        row->source_dialect != FULL_RESOURCE_CLASSIC ||
        row->source_dialect != r->callsite.dialect || row->source_old_bundle != 1 ||
        row->source_old_bundle != r->callsite.old_bundle ||
        row->source_view_id != resource->identity.view_id ||
        row->source_generation != resource->identity.generation ||
        row->source_size < 14 || row->source_offset > resource->size ||
        row->source_size > resource->size - row->source_offset ||
        !valid_sha(row->source_sha256) || !valid_sha(row->span_sha256))
        return false;
    digest_hex(resource->identity.sha256, room_hash);
    if (memcmp(room_hash, row->source_sha256, sizeof room_hash) ||
        !r->verify_bytes(resource->bytes, resource->size, room_hash, r->verify_opaque) ||
        !r->verify_bytes(resource->bytes + row->source_offset, row->source_size,
                         row->span_sha256, r->verify_opaque) ||
        memcmp(row->initial_bytes, resource->bytes + row->source_offset,
               row->source_size) ||
        /* The admitted source window is the authority for this milestone's
         * geometry. Earlier supported writes alter only the preposition
         * field; x/width must still agree with the original OBCD span. */
        row->bytes[7] != resource->bytes[row->source_offset + 7] ||
        row->bytes[9] != resource->bytes[row->source_offset + 9] ||
        row->object.local_slot == 0 ||
        row->source_local_slot != row->object.local_slot)
        return false;
    return true;
}

static const FullResourceEntry *find_room_resource(
    const ObjectVisualIntrinsicRequest *r, uint64_t view_id,
    uint64_t generation, const char room_sha[65])
{
    const FullResourceCatalog *catalog;
    if (!r || !r->resources || !r->resources->initialized ||
        r->resources->version != r->callsite.version ||
        r->resources->dialect != r->callsite.dialect ||
        (r->resources->catalog.entry_count && !r->resources->catalog.entries) ||
        r->resources->catalog.reset_epoch != r->resources->reset_epoch)
        return NULL;
    catalog = &r->resources->catalog;
    for (size_t i = 0; i < catalog->entry_count; ++i) {
        const FullResourceEntry *entry = &catalog->entries[i];
        char hash[65];
        if (entry->kind != FULL_RESOURCE_ROOM || entry->id != r->current_room ||
            entry->identity.view_id != view_id ||
            entry->identity.generation != generation)
            continue;
        digest_hex(entry->identity.sha256, hash);
        if (!memcmp(hash, room_sha, sizeof hash))
            return entry;
        return NULL;
    }
    return NULL;
}

static RoomScan scan_room(const ObjectVisualIntrinsicRequest *r)
{
    RoomScan scan = { .status = OBJECT_VISUAL_INTRINSIC_NEEDS_CONTEXT,
                      .anchor = UINT32_MAX, .match = UINT32_MAX };
    ObjectContextRuntime *ctx;
    const ObjectContextEntry *anchor = NULL;
    uint64_t view_id = 0, generation = 0;
    int32_t source_id = -1;
    uint32_t source_kind = UINT32_MAX;
    char source_sha[65] = {0};

    if (!r || !(ctx = r->object_context) || !ctx->local_complete ||
        (ctx->row_count && !ctx->rows) || ctx->row_count > ctx->row_capacity) {
        scan.needs = OBJECT_VISUAL_NEED_LOCAL_TABLE;
        return scan;
    }
    if (!r->current_room_known || r->current_room < 1 || r->current_room > 255) {
        scan.needs = OBJECT_VISUAL_NEED_ROOM_CONTEXT;
        return scan;
    }

    for (uint32_t i = 0; i < ctx->row_count; ++i) {
        const ObjectContextEntry *row = &ctx->rows[i];
        if (row->copy_kind != OBJECT_CONTEXT_LOCAL || row->source_id != r->current_room)
            continue;
        if (!row->bytes_available || !row->bytes || !row->initial_bytes) {
            scan.needs = OBJECT_VISUAL_NEED_LOCAL_WINDOW;
            return scan;
        }
        if (!anchor) {
            anchor = row;
            scan.anchor = i;
            view_id = row->source_view_id;
            generation = row->source_generation;
            source_id = row->source_id;
            source_kind = row->source_kind;
            memcpy(source_sha, row->source_sha256, sizeof source_sha);
        } else if (row->source_view_id != view_id ||
                   row->source_generation != generation ||
                   row->source_id != source_id || row->source_kind != source_kind ||
                   memcmp(row->source_sha256, source_sha, sizeof source_sha)) {
            scan.needs = OBJECT_VISUAL_NEED_ROOM_RESOURCE;
            return scan;
        }
        scan.row_count++;
        if (row->object.local_present && row->object.id == r->object_id &&
            (scan.match == UINT32_MAX ||
             row->object.local_slot < ctx->rows[scan.match].object.local_slot))
            scan.match = i;
    }

    if (!anchor) {
        /* Current catalogs can bind completeness through admitted room spans;
         * they do not bind a resource-backed room with no object rows. */
        scan.needs = OBJECT_VISUAL_NEED_LOCAL_WINDOW;
        return scan;
    }
    scan.resource = find_room_resource(r, view_id, generation, source_sha);
    if (!scan.resource) {
        scan.needs = OBJECT_VISUAL_NEED_ROOM_RESOURCE;
        return scan;
    }
    for (uint32_t i = 0; i < ctx->row_count; ++i) {
        const ObjectContextEntry *row = &ctx->rows[i];
        if (row->copy_kind == OBJECT_CONTEXT_LOCAL && row->source_id == r->current_room &&
            !source_entry_matches(row, scan.resource, r)) {
            scan.needs = OBJECT_VISUAL_NEED_LOCAL_WINDOW;
            return scan;
        }
    }
    if (scan.match != UINT32_MAX) {
        const ObjectContextEntry *row = &ctx->rows[scan.match];
        if (row->object.kind != OI_FOREGROUND || row->object.id <= 0 ||
            row->object.id > UINT16_MAX) {
            scan.status = OBJECT_VISUAL_INTRINSIC_INVALID;
            scan.needs = 0;
            return scan;
        }
    }
    scan.status = OBJECT_VISUAL_INTRINSIC_READY;
    scan.needs = 0;
    return scan;
}

static ObjectVisualIntrinsicStatus validate_request(
    const ObjectVisualIntrinsicRequest *r, uint32_t *needs)
{
    if (!r || !needs) return OBJECT_VISUAL_INTRINSIC_INVALID;
    *needs = 0;
    if ((unsigned)r->operation > OBJECT_VISUAL_INTRINSIC_OFF ||
        r->object_id < 0 || r->object_id > UINT16_MAX ||
        r->callsite.resolved_id != r->object_id)
        return OBJECT_VISUAL_INTRINSIC_INVALID;
    if (r->callsite.version != 1 && r->callsite.version != 2)
        return OBJECT_VISUAL_INTRINSIC_UNSUPPORTED;
    if (r->callsite.dialect != FULL_RESOURCE_CLASSIC ||
        r->callsite.old_bundle != 1 || !r->object_context ||
        r->object_context->version != r->callsite.version ||
        r->object_context->dialect != r->callsite.dialect ||
        r->object_context->old_bundle != r->callsite.old_bundle)
        return OBJECT_VISUAL_INTRINSIC_UNSUPPORTED;
    if (!r->copy_protection_known || r->copy_protection_disabled) {
        *needs = OBJECT_VISUAL_NEED_PROFILE;
        return OBJECT_VISUAL_INTRINSIC_NEEDS_CONTEXT;
    }
    if (!r->object_bindings || !r->object_bindings->object_table_known ||
        !r->object_bindings->state_known || !r->object_bindings->state ||
        r->object_bindings->table_count == 0 ||
        r->object_bindings->table_count > 65536 ||
        r->object_context->global_object_count <= 0 ||
        r->object_bindings->table_count != (size_t)r->object_context->global_object_count ||
        r->object_id >= (int32_t)r->object_bindings->table_count ||
        !r->object_catalog || !r->object_tables.state ||
        r->object_tables.state != r->object_bindings->state ||
        r->object_tables.count != r->object_bindings->table_count) {
        *needs = OBJECT_VISUAL_NEED_OBJECT_TABLE;
        return OBJECT_VISUAL_INTRINSIC_NEEDS_CONTEXT;
    }
    if (!r->current_room_known) {
        *needs = OBJECT_VISUAL_NEED_ROOM_CONTEXT;
        return OBJECT_VISUAL_INTRINSIC_NEEDS_CONTEXT;
    }
    if (!r->resources || !r->resources->initialized || !r->verify_bytes) {
        *needs = OBJECT_VISUAL_NEED_ROOM_RESOURCE;
        return OBJECT_VISUAL_INTRINSIC_NEEDS_CONTEXT;
    }
    if (!r->ui_context || !r->ui_context->classic_hidden_profile ||
        !r->ui_context->ui.initialized || !r->ui_context->ui.dirty_strips) {
        *needs = OBJECT_VISUAL_NEED_UI_CONTEXT;
        return OBJECT_VISUAL_INTRINSIC_NEEDS_CONTEXT;
    }
    if (!r->camera_context || !r->camera_context->profile.room_known ||
        r->camera_context->profile.room_id != r->current_room ||
        r->camera_context->profile.room_generation != r->actor_room_generation ||
        !scumm_ui_viewport_matches(r->ui_context, r->camera_context)) {
        *needs = OBJECT_VISUAL_NEED_VIEWPORT;
        return OBJECT_VISUAL_INTRINSIC_NEEDS_CONTEXT;
    }
    if (!r->validate_callsite || !valid_sha(r->callsite.code_sha256) ||
        !valid_sha(r->callsite.catalog_sha256) ||
        r->callsite.pc >= r->callsite.next_pc ||
        r->callsite.object_epoch != r->object_context->epoch ||
        memcmp(r->callsite.catalog_sha256, r->object_context->catalog_sha256, 65) ||
        r->ui_context->ui.screen_start_strip > r->ui_context->ui.screen_end_strip ||
        r->ui_context->ui.screen_end_strip >= r->ui_context->ui.strip_count ||
        !r->validate_callsite(&r->callsite, r->operation, r->validate_opaque)) {
        *needs = OBJECT_VISUAL_NEED_CALLSITE;
        return OBJECT_VISUAL_INTRINSIC_NEEDS_CONTEXT;
    }
    return OBJECT_VISUAL_INTRINSIC_READY;
}

static bool same_ui_before(const ObjectVisualIntrinsicRequest *r,
    const ObjectVisualIntrinsicStage *s)
{
    return r && s && r->ui_context &&
        r->ui_context->ui.generation == s->ui_generation &&
        object_visual_dirty_matches(&r->ui_context->ui, &s->dirty_delta,
                                    s->dirty_strips_before);
}

static bool callsite_equal(const ObjectContextCallsite *a,
                           const ObjectContextCallsite *b)
{
    return a && b && a->version == b->version && a->dialect == b->dialect &&
        a->old_bundle == b->old_bundle && a->operation == b->operation &&
        a->resolved_id == b->resolved_id && a->resolved_secondary == b->resolved_secondary &&
        a->view_id == b->view_id && a->pc == b->pc && a->next_pc == b->next_pc &&
        a->slot_generation == b->slot_generation && a->object_epoch == b->object_epoch &&
        a->slot == b->slot && !memcmp(a->code_sha256, b->code_sha256, 65) &&
        !memcmp(a->catalog_sha256, b->catalog_sha256, 65);
}

static bool state_delta_equal(const ObjectLogicDelta *a, const ObjectLogicDelta *b)
{
    return a->logical_id == b->logical_id && a->table_index == b->table_index &&
        a->kind == b->kind && a->field == b->field &&
        a->before == b->before && a->after == b->after;
}

static bool same_camera_before(const ObjectVisualIntrinsicRequest *r,
    const ObjectVisualIntrinsicStage *s)
{
    const ScummCameraContext *camera = r->camera_context;
    return camera && camera->reset_epoch == s->camera_reset_epoch &&
        camera->current.generation == s->camera_generation &&
        camera->current.screen_start_strip == s->camera_start_strip &&
        camera->profile.room_id == s->camera_room_id &&
        camera->profile.room_generation == s->camera_room_generation &&
        scumm_ui_viewport_matches(r->ui_context, camera);
}

static bool same_source_before(const ObjectVisualIntrinsicRequest *r,
    const ObjectVisualIntrinsicStage *s, const RoomScan *scan)
{
    const ObjectContextEntry *row;
    uint32_t index;
    if (scan->status != OBJECT_VISUAL_INTRINSIC_READY ||
        scan->anchor != s->room_anchor_row_index || scan->match != s->local_row_index ||
        scan->row_count != s->local_row_count || !scan->resource ||
        scan->resource->identity.view_id != s->source_view_id ||
        scan->resource->identity.generation != s->source_generation)
        return false;
    index = s->matched_local_row ? scan->match : scan->anchor;
    if (index >= r->object_context->row_count) return false;
    row = &r->object_context->rows[index];
    if (row->source_kind != s->source_kind || row->source_id != s->source_id ||
        row->source_view_id != s->source_view_id ||
        row->source_generation != s->source_generation ||
        row->source_offset != s->source_offset || row->source_size != s->source_size ||
        row->source_local_slot != s->source_local_slot ||
        row->source_version != s->source_version ||
        row->source_dialect != s->source_dialect ||
        row->source_old_bundle != s->source_old_bundle ||
        memcmp(row->source_sha256, s->source_sha256, 65) ||
        memcmp(row->span_sha256, s->source_span_sha256, 65) ||
        memcmp(row->bytes, s->source_bytes_before, s->source_size))
        return false;
    return true;
}

static ObjectVisualIntrinsicStatus state_preview(
    const ObjectVisualIntrinsicRequest *r, ObjectLogicDelta *delta)
{
    uint8_t *copy;
    ObjectLogicTables tables;
    ObjectLogicStatus result;
    if (r->object_tables.count == 0 || r->object_tables.count > 65536)
        return OBJECT_VISUAL_INTRINSIC_INVALID;
    copy = malloc(r->object_tables.count);
    if (!copy) return OBJECT_VISUAL_INTRINSIC_CAPACITY;
    memcpy(copy, r->object_tables.state, r->object_tables.count);
    tables = r->object_tables;
    tables.state = copy;
    result = object_logic_apply(r->callsite.version, (uint16_t)r->object_id,
        r->object_catalog, &tables, OBJECT_LOGIC_STATE,
        r->operation == OBJECT_VISUAL_INTRINSIC_ON ? OBJECT_LOGIC_OR : OBJECT_LOGIC_CLEAR,
        INTRINSIC_BIT, delta);
    free(copy);
    if (result == OBJECT_LOGIC_INVALID) return OBJECT_VISUAL_INTRINSIC_INVALID;
    if (result == OBJECT_LOGIC_MISSING) return OBJECT_VISUAL_INTRINSIC_NEEDS_CONTEXT;
    return OBJECT_VISUAL_INTRINSIC_READY;
}

ObjectVisualIntrinsicStatus object_visual_intrinsic_stage(
    const ObjectVisualIntrinsicRequest *r, ObjectVisualIntrinsicStage *s)
{
    uint32_t needs = 0;
    RoomScan scan;
    ObjectVisualIntrinsicStatus status;
    const ObjectContextEntry *geometry_row;
    const ObjectInventoryHeadlessUI *ui;

    if (!s) return OBJECT_VISUAL_INTRINSIC_INVALID;
    memset(s, 0, sizeof *s);
    s->status = OBJECT_VISUAL_INTRINSIC_INVALID;
    s->local_row_index = UINT32_MAX;
    s->room_anchor_row_index = UINT32_MAX;
    if (!r) return s->status;
    status = validate_request(r, &needs);
    if (status != OBJECT_VISUAL_INTRINSIC_READY) {
        s->status = status;
        s->needs = needs;
        return status;
    }
    if (r->object_id == 0) {
        s->status = OBJECT_VISUAL_INTRINSIC_NEEDS_CONTEXT;
        s->needs = OBJECT_VISUAL_NEED_EMPTY_SLOT_GEOMETRY;
        return s->status;
    }
    if (r->object_context->mutation_generation == UINT64_MAX ||
        r->ui_context->ui.generation == UINT64_MAX) {
        s->status = OBJECT_VISUAL_INTRINSIC_CAPACITY;
        return s->status;
    }
    scan = scan_room(r);
    if (scan.status != OBJECT_VISUAL_INTRINSIC_READY) {
        s->status = scan.status;
        s->needs = scan.needs;
        return s->status;
    }

    status = state_preview(r, &s->state_delta);
    if (status != OBJECT_VISUAL_INTRINSIC_READY) {
        s->status = status;
        s->needs = status == OBJECT_VISUAL_INTRINSIC_NEEDS_CONTEXT ?
            OBJECT_VISUAL_NEED_OBJECT_TABLE : 0;
        return s->status;
    }
    s->state_would_change = s->state_delta.before != s->state_delta.after;
    s->table_index = s->state_delta.table_index;
    s->object_id = r->object_id;
    s->operation = r->operation;
    s->local_row_index = scan.match;
    s->room_anchor_row_index = scan.anchor;
    s->local_row_count = scan.row_count;
    s->matched_local_row = scan.match != UINT32_MAX;
    geometry_row = &r->object_context->rows[s->matched_local_row ? scan.match : scan.anchor];
    s->local_slot = geometry_row->object.local_slot;
    s->source_kind = geometry_row->source_kind;
    s->source_id = geometry_row->source_id;
    s->source_view_id = geometry_row->source_view_id;
    s->source_generation = geometry_row->source_generation;
    s->source_offset = geometry_row->source_offset;
    s->source_size = geometry_row->source_size;
    s->source_local_slot = geometry_row->source_local_slot;
    s->source_version = geometry_row->source_version;
    s->source_dialect = geometry_row->source_dialect;
    s->source_old_bundle = geometry_row->source_old_bundle;
    memcpy(s->source_sha256, geometry_row->source_sha256, 65);
    memcpy(s->source_span_sha256, geometry_row->span_sha256, 65);
    s->source_bytes_before = malloc(geometry_row->source_size);
    if (!s->source_bytes_before) {
        s->status = OBJECT_VISUAL_INTRINSIC_CAPACITY;
        goto fail;
    }
    memcpy(s->source_bytes_before, geometry_row->bytes, geometry_row->source_size);

    ui = &r->ui_context->ui;
    s->dirty_strips_before = malloc(ui->strip_count);
    s->dirty_strips_after = malloc(ui->strip_count);
    if (!s->dirty_strips_before || !s->dirty_strips_after) {
        s->status = OBJECT_VISUAL_INTRINSIC_CAPACITY;
        goto fail;
    }
    memcpy(s->dirty_strips_before, ui->dirty_strips, ui->strip_count);
    {
        uint8_t x = s->matched_local_row ? geometry_row->bytes[7] : 0;
        uint8_t width = s->matched_local_row ? geometry_row->bytes[9] : 0;
        ObjectVisualDirtyStatus dirty_status = object_visual_dirty_plan(
            ui, s->matched_local_row != 0, x, width, s->dirty_strips_after,
            ui->strip_count, &s->dirty_delta);
        if (dirty_status != OBJECT_VISUAL_DIRTY_READY) {
            s->status = dirty_status == OBJECT_VISUAL_DIRTY_CAPACITY ?
                OBJECT_VISUAL_INTRINSIC_CAPACITY :
                dirty_status == OBJECT_VISUAL_DIRTY_INVALID ?
                OBJECT_VISUAL_INTRINSIC_INVALID : OBJECT_VISUAL_INTRINSIC_NEEDS_CONTEXT;
            s->needs = dirty_status == OBJECT_VISUAL_DIRTY_NEEDS_VIEWPORT ?
                OBJECT_VISUAL_NEED_VIEWPORT : 0;
            goto fail;
        }
        s->ui_strip_count = ui->strip_count;
        s->ui_screen_start_strip = ui->screen_start_strip;
        s->ui_screen_end_strip = ui->screen_end_strip;
        s->ui_epoch = ui->epoch;
        s->ui_generation = ui->generation;
        s->object_redraw_before = s->dirty_delta.object_redraw_before;
        s->object_redraw_after = s->dirty_delta.object_redraw_after;
        s->object_strip_redraw_before = s->dirty_delta.object_strip_redraw_before;
        s->object_strip_redraw_after = s->dirty_delta.object_strip_redraw_after;
        s->object_draw_queue_before = s->dirty_delta.object_draw_queue_before;
        s->object_draw_queue_after = s->dirty_delta.object_draw_queue_after;
        s->background_before = s->dirty_delta.background_before;
        s->background_after = s->dirty_delta.background_after;
        s->geometry_x_strip = x;
        s->geometry_width_strips = width;
    }

    s->object_epoch = r->object_context->epoch;
    s->object_mutation_generation = r->object_context->mutation_generation;
    s->resource_reset_epoch = r->resources->reset_epoch;
    s->resource_catalog_reset_epoch = r->resources->catalog.reset_epoch;
    s->camera_reset_epoch = r->camera_context->reset_epoch;
    s->camera_generation = r->camera_context->current.generation;
    s->camera_start_strip = r->camera_context->current.screen_start_strip;
    s->camera_room_id = r->camera_context->profile.room_id;
    s->camera_room_generation = r->camera_context->profile.room_generation;
    s->actor_room_generation = r->actor_room_generation;
    s->current_room = r->current_room;
    s->owner_table_ptr = r->object_tables.owner;
    s->state_table_ptr = r->object_tables.state;
    s->object_table_count = r->object_tables.count;
    s->owner_before = r->object_tables.owner ? r->object_tables.owner[s->table_index] : 0;
    s->state_before = r->object_tables.state[s->table_index];
    s->callsite = r->callsite;
    s->object_context_ptr = r->object_context;
    s->resources_ptr = r->resources;
    s->object_catalog_ptr = r->object_catalog;
    s->ui_context_ptr = r->ui_context;
    s->camera_context_ptr = r->camera_context;
    s->status = OBJECT_VISUAL_INTRINSIC_READY;
    s->needs = 0;
    return s->status;

fail:
    {
        ObjectVisualIntrinsicStatus failure = s->status;
        uint32_t failure_needs = s->needs;
        object_visual_intrinsic_stage_clear(s);
        s->status = failure;
        s->needs = failure_needs;
        return failure;
    }
}

ObjectVisualIntrinsicStatus object_visual_intrinsic_apply(
    const ObjectVisualIntrinsicRequest *r, ObjectVisualIntrinsicStage *s)
{
    uint32_t needs = 0;
    RoomScan scan;
    ObjectLogicDelta preview, applied_delta;
    ObjectVisualIntrinsicStatus status;
    ObjectLogicStatus logic_status;
    ObjectLogicTables tables;
    uint8_t *state_copy;

    if (!r || !s || s->status != OBJECT_VISUAL_INTRINSIC_READY || s->applied)
        return OBJECT_VISUAL_INTRINSIC_INVALID;
    status = validate_request(r, &needs);
    if (status != OBJECT_VISUAL_INTRINSIC_READY) return status;
    if (r->object_context != s->object_context_ptr || r->resources != s->resources_ptr ||
        r->object_catalog != s->object_catalog_ptr || r->ui_context != s->ui_context_ptr ||
        r->camera_context != s->camera_context_ptr || r->object_tables.owner != s->owner_table_ptr ||
        r->object_tables.state != s->state_table_ptr ||
        r->object_tables.count != s->object_table_count ||
        r->object_context->epoch != s->object_epoch ||
        r->object_context->mutation_generation != s->object_mutation_generation ||
        r->resources->reset_epoch != s->resource_reset_epoch ||
        r->resources->catalog.reset_epoch != s->resource_catalog_reset_epoch ||
        r->ui_context->ui.epoch != s->ui_epoch ||
        r->camera_context->reset_epoch != s->camera_reset_epoch ||
        r->actor_room_generation != s->actor_room_generation ||
        r->current_room != s->current_room ||
        r->camera_context->current.generation != s->camera_generation ||
        r->camera_context->current.screen_start_strip != s->camera_start_strip ||
        r->camera_context->profile.room_id != s->camera_room_id ||
        r->camera_context->profile.room_generation != s->camera_room_generation ||
        r->operation != s->operation ||
        !callsite_equal(&r->callsite, &s->callsite) ||
        r->object_tables.state[s->table_index] != s->state_before ||
        (r->object_tables.owner && r->object_tables.owner[s->table_index] != s->owner_before) ||
        !same_ui_before(r, s) || !same_camera_before(r, s))
        return OBJECT_VISUAL_INTRINSIC_STALE;

    scan = scan_room(r);
    if (!same_source_before(r, s, &scan)) return OBJECT_VISUAL_INTRINSIC_STALE;
    if (!r->validate_callsite(&r->callsite, r->operation, r->validate_opaque))
        return OBJECT_VISUAL_INTRINSIC_STALE;
    state_copy = malloc(r->object_tables.count);
    if (!state_copy) return OBJECT_VISUAL_INTRINSIC_CAPACITY;
    memcpy(state_copy, r->object_tables.state, r->object_tables.count);
    tables = r->object_tables;
    tables.state = state_copy;
    status = OBJECT_VISUAL_INTRINSIC_READY;
    logic_status = object_logic_apply(r->callsite.version, (uint16_t)r->object_id,
        r->object_catalog, &tables, OBJECT_LOGIC_STATE,
        r->operation == OBJECT_VISUAL_INTRINSIC_ON ? OBJECT_LOGIC_OR : OBJECT_LOGIC_CLEAR,
        INTRINSIC_BIT, &preview);
    free(state_copy);
    if ((logic_status != OBJECT_LOGIC_CHANGED && logic_status != OBJECT_LOGIC_UNCHANGED) ||
        !state_delta_equal(&preview, &s->state_delta))
        return logic_status == OBJECT_LOGIC_INVALID ? OBJECT_VISUAL_INTRINSIC_INVALID :
            OBJECT_VISUAL_INTRINSIC_STALE;

    /* No validation or allocation follows the first live write. */
    tables = r->object_tables;
    logic_status = object_logic_apply(r->callsite.version, (uint16_t)r->object_id,
        r->object_catalog, &tables, OBJECT_LOGIC_STATE,
        r->operation == OBJECT_VISUAL_INTRINSIC_ON ? OBJECT_LOGIC_OR : OBJECT_LOGIC_CLEAR,
        INTRINSIC_BIT, &applied_delta);
    if ((logic_status != OBJECT_LOGIC_CHANGED && logic_status != OBJECT_LOGIC_UNCHANGED) ||
        !state_delta_equal(&applied_delta, &s->state_delta)) {
        r->object_tables.state[s->table_index] = s->state_before;
        return OBJECT_VISUAL_INTRINSIC_STALE;
    }
    ObjectInventoryHeadlessUI *ui = &r->ui_context->ui;
    object_visual_dirty_commit(ui, &s->dirty_delta, s->dirty_strips_after);
    r->object_context->mutation_generation++;
    s->applied = 1;
    return status;
}

void object_visual_intrinsic_stage_clear(ObjectVisualIntrinsicStage *s)
{
    if (!s) return;
    free(s->source_bytes_before);
    free(s->dirty_strips_before);
    free(s->dirty_strips_after);
    memset(s, 0, sizeof *s);
}
