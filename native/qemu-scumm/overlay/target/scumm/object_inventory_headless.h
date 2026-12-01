/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDB_SCUMM_OBJECT_INVENTORY_HEADLESS_H
#define FDB_SCUMM_OBJECT_INVENTORY_HEADLESS_H

#include "object_context.h"
#include "scheduler.h"
#include "early.h"

typedef enum ObjectInventoryHeadlessStatus {
    OIHH_READY,
    OIHH_NOOP,
    OIHH_PENDING_CONTEXT,
    OIHH_PENDING_SOURCE_HOOK,
    OIHH_INVALID,
    OIHH_STALE,
    OIHH_CAPACITY
} ObjectInventoryHeadlessStatus;

typedef struct ObjectInventoryGameProfile {
    uint8_t game_identity_known, maniac_game;
    uint8_t copy_protection_known, copy_protection_disabled;
} ObjectInventoryGameProfile;
/* CPU-derived proof for the sole supported no-scheduler root case. This is
 * transient execution evidence, never a caller-provided acknowledgement. */
typedef struct ObjectInventoryRootScopeProof {
    uint8_t present, raw_root, no_scheduler, no_root_slots;
    uint8_t no_multiglobal, scheduling_disabled, zero_script_resources;
    uint32_t root_resource_kind;
    int32_t root_resource_id;
    uint64_t root_view_id;
    char root_resource_sha256[OBJECT_CONTEXT_SHA256_HEX];
    uint32_t active_slot;
    uint64_t active_generation;
    char active_code_sha256[OBJECT_CONTEXT_SHA256_HEX];
} ObjectInventoryRootScopeProof;
/* Transient reads from the owning interpreter. The QEMU adapter must derive
 * current_room from the live actor/runtime authority and ego_owner from the
 * version-selected global variable on each stage and apply call. */
typedef struct ObjectInventoryHeadlessInputs {
    uint8_t room_known, ego_owner_known;
    int32_t current_room, ego_owner;
    ObjectInventoryRootScopeProof root_scope;
} ObjectInventoryHeadlessInputs;

/* Persistent logical display state for the bounded headless renderer profile.
 * dirty_strips records USAGE_BIT_DIRTY as one boolean per strip. It records
 * invalidation only, never pixels or completed drawing. */
typedef struct ObjectInventoryHeadlessUI {
    uint8_t initialized, background_needs_redraw;
    uint16_t strip_count, screen_start_strip, screen_end_strip;
    uint8_t *dirty_strips, *initial_dirty_strips;
    uint32_t object_draw_queue_count, initial_draw_queue_count;
    uint32_t object_redraw_count, initial_object_redraw_count;
    uint32_t object_strip_redraw_count, initial_object_strip_redraw_count;
    uint8_t initial_background_needs_redraw;
    int32_t mouse_over_box, initial_mouse_over_box;
    uint64_t epoch, generation;
} ObjectInventoryHeadlessUI;

typedef struct ObjectInventoryHeadlessStage {
    ObjectInventoryHeadlessStatus status;
    ObjectContextStage object_stage;
    uint64_t epoch, context_generation, ui_epoch, ui_generation;
    uint32_t table_index, source_row_index, dirty_source_row_index, dirty_strip_events;
    uint32_t source_size, source_offset, source_kind;
    int32_t source_id;
    uint16_t source_local_slot;
    uint64_t source_view_id, source_generation;
    uint8_t source_version, source_dialect, source_old_bundle;
    char source_sha256[OBJECT_CONTEXT_SHA256_HEX];
    char source_span_sha256[OBJECT_CONTEXT_SHA256_HEX];
    uint8_t *source_bytes_before;
    uint8_t *dirty_source_bytes_before;
    uint32_t dirty_source_size;
    uint16_t inventory_slot;
    uint8_t operation, no_change, owner_before, owner_after;
    uint8_t used_root_scope_proof;
    ObjectInventoryRootScopeProof root_scope_before;
    uint8_t state_before, state_after;
    int32_t current_room, ego_owner_value;
    uint8_t room_known, ego_owner_known, user_state_before;
    int32_t object_id;
    int32_t mouse_over_before, mouse_over_after;
    uint32_t object_redraw_count_after, object_strip_redraw_count_after;
    uint32_t object_draw_queue_count_after;
    uint32_t object_draw_queue_count_before;
    uint32_t object_redraw_count_before, object_strip_redraw_count_before;
    uint8_t background_needs_redraw_after;
    uint8_t background_needs_redraw_before;
    uint8_t *dirty_strips_before, *dirty_strips_after;
    uint16_t dirty_strip_count;
    ObjectContextEntry inventory_entry;
    uint8_t has_inventory_entry;
} ObjectInventoryHeadlessStage;

ObjectInventoryHeadlessStatus object_inventory_headless_ui_init(
    ObjectInventoryHeadlessUI *ui, uint64_t epoch, uint16_t strip_count,
    uint16_t screen_start_strip, uint16_t screen_end_strip,
    const uint8_t *initial_dirty_strips, uint32_t draw_queue_count,
    uint32_t object_redraw_count, uint32_t object_strip_redraw_count,
    bool background_needs_redraw, int32_t mouse_over_box);
void object_inventory_headless_ui_free(ObjectInventoryHeadlessUI *ui);
ObjectInventoryHeadlessStatus object_inventory_headless_ui_reset(
    ObjectInventoryHeadlessUI *ui, uint64_t expected_epoch, uint64_t next_epoch);

/* Supports source-bound v2/classic/old-bundle owner and nonfloating pickup
 * semantics. Owner=0 additionally requires an authoritative all-global
 * scheduler proof or the CPU-derived isolated-root scope proof, and no
 * resource copies that this profile cannot retire.
 * Pickup requires complete local geometry, inventory, UI invalidation, and
 * game-hook inputs. A READY stage is still side-effect-free. */
ObjectInventoryHeadlessStatus object_inventory_headless_stage(
    ObjectContextRuntime *context, const ObjectContextCallsite *callsite,
    const ObjectContextBindings *bindings, const ScummRuntime *runtime,
    const ScummScheduler *scheduler, const ObjectInventoryGameProfile *game,
    const ObjectInventoryHeadlessInputs *inputs,
    const ObjectInventoryHeadlessUI *ui,
    ObjectContextValidateCallsite validate, void *validate_opaque,
    ObjectInventoryHeadlessStage *stage);

/* Rechecks source callsite, owner/state arrays, source bytes, UI state and
 * epochs before a single in-process commit. No guest ACK or renderer claim. */
ObjectInventoryHeadlessStatus object_inventory_headless_apply(
    ObjectContextRuntime *context, const ObjectContextCallsite *callsite,
    const ObjectContextBindings *bindings, uint8_t *owner, uint8_t *state,
    ScummRuntime *runtime,
    const ScummScheduler *scheduler, const ObjectInventoryGameProfile *game,
    const ObjectInventoryHeadlessInputs *inputs,
    ObjectInventoryHeadlessUI *ui,
    ObjectContextValidateCallsite validate, void *validate_opaque,
    ObjectInventoryHeadlessStage *stage);
void object_inventory_headless_stage_clear(ObjectInventoryHeadlessStage *stage);

#endif
