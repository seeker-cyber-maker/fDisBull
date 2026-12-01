/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDB_SCUMM_OBJECT_VISUAL_DIRTY_H
#define FDB_SCUMM_OBJECT_VISUAL_DIRTY_H

#include "ui_context.h"

typedef enum ObjectVisualDirtyStatus {
    OBJECT_VISUAL_DIRTY_READY=0,
    OBJECT_VISUAL_DIRTY_NEEDS_VIEWPORT,
    OBJECT_VISUAL_DIRTY_INVALID,
    OBJECT_VISUAL_DIRTY_CAPACITY
} ObjectVisualDirtyStatus;

typedef struct ObjectVisualDirtyDelta {
    uint64_t epoch, generation;
    uint16_t strip_count, screen_start_strip, screen_end_strip;
    uint32_t object_redraw_before, object_redraw_after;
    uint32_t object_strip_redraw_before, object_strip_redraw_after;
    uint32_t object_draw_queue_before, object_draw_queue_after;
    uint8_t background_before, background_after;
    uint8_t matched, geometry_x_strip, geometry_width_strips;
} ObjectVisualDirtyDelta;

/* Pure model of markObjectRectAsDirty followed by clearDrawObjectQueue.
 * `dirty_after` must hold strip_count bytes. It is filled from the current
 * bitmap and edited only in memory. The source caller supplies the first
 * physical matching object's old-bundle geometry, or matched=false. */
ObjectVisualDirtyStatus object_visual_dirty_plan(
    const ObjectInventoryHeadlessUI *ui, bool matched,
    uint8_t x_strip, uint8_t width_strips,
    uint8_t *dirty_after, size_t dirty_capacity,
    ObjectVisualDirtyDelta *delta);

/* Called during the preflight phase before any earlier source mutation. */
bool object_visual_dirty_matches(const ObjectInventoryHeadlessUI *ui,
    const ObjectVisualDirtyDelta *delta, const uint8_t *dirty_before);

/* Infallible commit after object_visual_dirty_matches and the source's earlier
 * state mutation have both been validated. No renderer or pixel work occurs. */
void object_visual_dirty_commit(ObjectInventoryHeadlessUI *ui,
    const ObjectVisualDirtyDelta *delta, const uint8_t *dirty_after);

#endif
