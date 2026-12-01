/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_INVENTORY_UI_LOGIC_H
#define FDISBULL_SCUMM_INVENTORY_UI_LOGIC_H

#include "early.h"
#include "object_inventory_headless.h"
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef enum ScummInventoryUiOperation {
    SCUMM_INVENTORY_UI_SCRIPT=0,
    SCUMM_INVENTORY_UI_SCRIPT_EX=1
} ScummInventoryUiOperation;
typedef enum ScummInventoryUiStatus {
    SCUMM_INVENTORY_UI_READY=0,
    SCUMM_INVENTORY_UI_NEEDS_CONTEXT,
    SCUMM_INVENTORY_UI_PENDING_RENDERER,
    SCUMM_INVENTORY_UI_INVALID,
    SCUMM_INVENTORY_UI_STALE
} ScummInventoryUiStatus;
enum ScummInventoryUiNeed {
    SCUMM_INVENTORY_UI_NEED_PROFILE=1u<<0,
    SCUMM_INVENTORY_UI_NEED_UI_STATE=1u<<1,
    SCUMM_INVENTORY_UI_NEED_VARIABLES=1u<<2,
    SCUMM_INVENTORY_UI_NEED_INVENTORY_RENDER=1u<<4,
    SCUMM_INVENTORY_UI_NEED_SENTENCE_RENDER=1u<<5
};
typedef struct ScummInventoryUiPlan {
    ScummInventoryUiStatus status;
    uint32_t needs;
    uint8_t version, dialect, operation;
    uint8_t inventory_redraw_entered, inventory_hidden_return;
    uint8_t sentence_called, sentence_lookup_done, sentence_hidden_return;
    uint8_t inventory_ui_active, sentence_ui_active;
    uint64_t ui_epoch, ui_generation;
    uint8_t user_state_before;
    int32_t mouse_over_before, mouse_over_after;
    int32_t sentence_verb_value, sentence_verb_slot;
    uint32_t variable_count, verb_count;
} ScummInventoryUiPlan;

/* Implements the hidden-interface path of ScummEngine_v2's inventory redraw
 * and drawSentence call ordering. vars is the actual signed resolved variable
 * array (ScummFullState in full mode); version 1/2 Ex reads vars[26]. The
 * pinned MAXS handler sets `_numVerbs` to SCUMM_VERBS (100). */
ScummInventoryUiStatus scumm_inventory_ui_plan(
    const ScummRuntime *runtime, const int32_t *vars, size_t variable_count,
    unsigned version, unsigned dialect,
    ScummInventoryUiOperation operation, const ObjectInventoryHeadlessUI *ui,
    ScummInventoryUiPlan *plan);

/* Applies only plans whose inventory and sentence surfaces both take their
 * source hidden-return paths. It changes the shared hover state and generation
 * only; it does not claim drawing or text composition. */
ScummInventoryUiStatus scumm_inventory_ui_apply(
    ScummRuntime *runtime, const int32_t *vars, size_t variable_count,
    unsigned version, unsigned dialect,
    ScummInventoryUiOperation operation, ObjectInventoryHeadlessUI *ui,
    const ScummInventoryUiPlan *plan);

#endif
