/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "object_visual_dirty.h"
#include <string.h>

ObjectVisualDirtyStatus object_visual_dirty_plan(
    const ObjectInventoryHeadlessUI *ui, bool matched,
    uint8_t x, uint8_t width, uint8_t *after, size_t capacity,
    ObjectVisualDirtyDelta *delta)
{
    if (!ui || !delta || !ui->initialized || !ui->dirty_strips || !after ||
        !ui->strip_count || capacity < ui->strip_count ||
        ui->background_needs_redraw > 1 ||
        ui->screen_start_strip > ui->screen_end_strip ||
        ui->screen_end_strip >= ui->strip_count)
        return OBJECT_VISUAL_DIRTY_NEEDS_VIEWPORT;
    if (ui->generation == UINT64_MAX) return OBJECT_VISUAL_DIRTY_CAPACITY;
    for (uint16_t i = 0; i < ui->strip_count; ++i)
        if (ui->dirty_strips[i] > 1) return OBJECT_VISUAL_DIRTY_INVALID;

    *delta = (ObjectVisualDirtyDelta){
        .epoch=ui->epoch,.generation=ui->generation,
        .strip_count=ui->strip_count,
        .screen_start_strip=ui->screen_start_strip,
        .screen_end_strip=ui->screen_end_strip,
        .object_redraw_before=ui->object_redraw_count,
        .object_redraw_after=ui->object_redraw_count+UINT32_C(1),
        .object_strip_redraw_before=ui->object_strip_redraw_count,
        .object_strip_redraw_after=ui->object_strip_redraw_count,
        .object_draw_queue_before=ui->object_draw_queue_count,
        .object_draw_queue_after=0,
        .background_before=ui->background_needs_redraw,
        .background_after=matched ? 1 : ui->background_needs_redraw,
        .matched=(uint8_t)matched,
        .geometry_x_strip=matched?x:0,
        .geometry_width_strips=matched?width:0};
    memcpy(after, ui->dirty_strips, ui->strip_count);

    if (matched) {
        uint32_t low = x > ui->screen_start_strip ? x : ui->screen_start_strip;
        uint32_t high = (uint32_t)x + width;
        uint32_t screen_high = (uint32_t)ui->screen_end_strip + 1u;
        if (high > screen_high) high = screen_high;
        if (low > screen_high) low = screen_high;
        if (high < low) high = low;
        if (high > ui->strip_count || low > ui->strip_count)
            return OBJECT_VISUAL_DIRTY_NEEDS_VIEWPORT;
        for (uint32_t strip = low; strip < high; ++strip) {
            after[strip] = 1;
            /* Source increments this counter for each visited strip even if
             * the corresponding usage bit was already dirty. */
            delta->object_strip_redraw_after++;
        }
    }
    return OBJECT_VISUAL_DIRTY_READY;
}

bool object_visual_dirty_matches(const ObjectInventoryHeadlessUI *ui,
    const ObjectVisualDirtyDelta *d, const uint8_t *before)
{
    return ui && d && before && ui->initialized && ui->dirty_strips &&
        ui->generation != UINT64_MAX &&
        ui->epoch == d->epoch && ui->generation == d->generation &&
        ui->strip_count == d->strip_count &&
        ui->screen_start_strip == d->screen_start_strip &&
        ui->screen_end_strip == d->screen_end_strip &&
        ui->object_redraw_count == d->object_redraw_before &&
        ui->object_strip_redraw_count == d->object_strip_redraw_before &&
        ui->object_draw_queue_count == d->object_draw_queue_before &&
        ui->background_needs_redraw == d->background_before &&
        !memcmp(ui->dirty_strips, before, d->strip_count);
}

void object_visual_dirty_commit(ObjectInventoryHeadlessUI *ui,
    const ObjectVisualDirtyDelta *d, const uint8_t *after)
{
    memcpy(ui->dirty_strips, after, d->strip_count);
    ui->object_redraw_count = d->object_redraw_after;
    ui->object_strip_redraw_count = d->object_strip_redraw_after;
    ui->object_draw_queue_count = d->object_draw_queue_after;
    ui->background_needs_redraw = d->background_after;
    ui->generation++;
}
