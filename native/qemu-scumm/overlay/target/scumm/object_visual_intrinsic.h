/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDB_SCUMM_OBJECT_VISUAL_INTRINSIC_H
#define FDB_SCUMM_OBJECT_VISUAL_INTRINSIC_H

#include "object_context.h"
#include "object_logic.h"
#include "full_resource_runtime.h"
#include "ui_context.h"
#include "object_visual_dirty.h"

typedef enum ObjectVisualIntrinsicOperation {
    OBJECT_VISUAL_INTRINSIC_ON=0,
    OBJECT_VISUAL_INTRINSIC_OFF=1
} ObjectVisualIntrinsicOperation;

typedef enum ObjectVisualIntrinsicStatus {
    OBJECT_VISUAL_INTRINSIC_READY=0,
    OBJECT_VISUAL_INTRINSIC_NEEDS_CONTEXT,
    OBJECT_VISUAL_INTRINSIC_INVALID,
    OBJECT_VISUAL_INTRINSIC_STALE,
    OBJECT_VISUAL_INTRINSIC_CAPACITY,
    OBJECT_VISUAL_INTRINSIC_UNSUPPORTED
} ObjectVisualIntrinsicStatus;

enum ObjectVisualIntrinsicNeed {
    OBJECT_VISUAL_NEED_PROFILE=1u<<0,
    OBJECT_VISUAL_NEED_OBJECT_TABLE=1u<<1,
    OBJECT_VISUAL_NEED_ROOM_CONTEXT=1u<<2,
    OBJECT_VISUAL_NEED_ROOM_RESOURCE=1u<<3,
    OBJECT_VISUAL_NEED_LOCAL_TABLE=1u<<4,
    OBJECT_VISUAL_NEED_LOCAL_WINDOW=1u<<5,
    OBJECT_VISUAL_NEED_EMPTY_SLOT_GEOMETRY=1u<<6,
    OBJECT_VISUAL_NEED_UI_CONTEXT=1u<<7,
    OBJECT_VISUAL_NEED_VIEWPORT=1u<<8,
    OBJECT_VISUAL_NEED_CALLSITE=1u<<9
};

/* The validator authenticates the canonical decoded/resolved instruction at
 * its live callsite. This leaf consumes no bytecode and does not emulate it. */
typedef bool (*ObjectVisualIntrinsicValidateCallsite)(
    const ObjectContextCallsite *callsite,
    ObjectVisualIntrinsicOperation operation, void *opaque);

typedef struct ObjectVisualIntrinsicRequest {
    ObjectVisualIntrinsicOperation operation;
    int32_t object_id;
    uint8_t copy_protection_known, copy_protection_disabled;
    uint8_t current_room_known;
    int32_t current_room;
    uint64_t actor_room_generation;
    ObjectContextCallsite callsite;

    ObjectContextRuntime *object_context;
    const ObjectContextBindings *object_bindings;
    const ObjectLogicCatalog *object_catalog;
    ObjectLogicTables object_tables;
    FullResourceRuntime *resources;
    ScummUIContext *ui_context;
    ScummCameraContext *camera_context;

    FullResourceVerifyBytes verify_bytes;
    void *verify_opaque;
    ObjectVisualIntrinsicValidateCallsite validate_callsite;
    void *validate_opaque;
} ObjectVisualIntrinsicRequest;

typedef struct ObjectVisualIntrinsicStage {
    ObjectVisualIntrinsicStatus status;
    uint32_t needs;
    int32_t object_id;
    uint32_t table_index;
    ObjectVisualIntrinsicOperation operation;
    ObjectLogicDelta state_delta;
    ObjectVisualDirtyDelta dirty_delta;
    uint8_t state_would_change, matched_local_row;
    uint32_t local_row_index, room_anchor_row_index, local_row_count;
    uint16_t local_slot;
    uint32_t source_kind, source_size, source_offset;
    int32_t source_id;
    uint16_t source_local_slot;
    uint64_t source_view_id, source_generation;
    uint8_t source_version, source_dialect, source_old_bundle;
    char source_sha256[OBJECT_CONTEXT_SHA256_HEX];
    char source_span_sha256[OBJECT_CONTEXT_SHA256_HEX];
    uint8_t geometry_x_strip, geometry_width_strips;

    uint64_t object_epoch, object_mutation_generation;
    uint64_t resource_reset_epoch, resource_catalog_reset_epoch;
    uint64_t ui_epoch, ui_generation, camera_reset_epoch, camera_generation;
    uint64_t actor_room_generation;
    int32_t current_room;
    int32_t camera_start_strip;
    int32_t camera_room_id;
    uint64_t camera_room_generation;
    uint16_t ui_strip_count, ui_screen_start_strip, ui_screen_end_strip;

    const uint8_t *owner_table_ptr, *state_table_ptr;
    size_t object_table_count;
    uint8_t owner_before, state_before;
    ObjectContextCallsite callsite;
    uint8_t *source_bytes_before;
    uint8_t *dirty_strips_before, *dirty_strips_after;
    uint32_t object_redraw_before, object_redraw_after;
    uint32_t object_strip_redraw_before, object_strip_redraw_after;
    uint32_t object_draw_queue_before, object_draw_queue_after;
    uint8_t background_before, background_after;
    ObjectContextRuntime *object_context_ptr;
    FullResourceRuntime *resources_ptr;
    const ObjectLogicCatalog *object_catalog_ptr;
    ScummUIContext *ui_context_ptr;
    ScummCameraContext *camera_context_ptr;
    uint8_t applied;
} ObjectVisualIntrinsicStage;

/* Bounded source profile: v1/v2 Classic GF_OLD_BUNDLE, authored copy
 * protection enabled, and a source-bound current-room local object model.
 * Local pixels are never claimed: the output is logical invalidation only. */
ObjectVisualIntrinsicStatus object_visual_intrinsic_stage(
    const ObjectVisualIntrinsicRequest *request,
    ObjectVisualIntrinsicStage *stage);

/* Revalidates the live identities and commits state -> markObjectRectAsDirty
 * logical effects -> clearDrawObjectQueue as one in-process transaction. */
ObjectVisualIntrinsicStatus object_visual_intrinsic_apply(
    const ObjectVisualIntrinsicRequest *request,
    ObjectVisualIntrinsicStage *stage);

void object_visual_intrinsic_stage_clear(ObjectVisualIntrinsicStage *stage);

#endif
