/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_TEXT_UI_HEADLESS_H
#define FDISBULL_TEXT_UI_HEADLESS_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#define TEXT_UI_MAX_STRIPS 256
/* Classic v0-v2 fixed 8x8, no shadows/CJK; coordinates are screen pixels.
 * Dirty arrays are the existing virtual screen's tdirty/bdirty authorities,
 * distinct from room gfx usage bits. No pixels or speech are represented. */
typedef struct { int32_t left,top,right,bottom; } TextUIRect;
typedef struct {
 uint64_t epoch,generation; bool has_mask,post_gui_mask,first_char,focus_active;
 uint16_t text_screen; int32_t left,top,right,next_left,next_top;
 TextUIRect text_rect,focus;
} TextUIState;
typedef struct { uint16_t id,strip_count; int32_t topline,height; int32_t *tdirty,*bdirty; } TextUIVirtualScreen;
typedef enum { TEXT_UI_OK,TEXT_UI_INVALID,TEXT_UI_STALE,TEXT_UI_NEEDS_RESTORE,TEXT_UI_NEEDS_SCREEN,TEXT_UI_CAPACITY } TextUIStatus;
typedef enum { TEXT_UI_RESTORE_EMPTY,TEXT_UI_FOCUS_CLEAR,TEXT_UI_FOCUS_SET,TEXT_UI_GLYPH,TEXT_UI_ADVANCE } TextUIOperation;
typedef struct {
 TextUIState before,after;uint16_t screen_id,strip_count;int32_t screen_topline,screen_height;
 int32_t before_top[TEXT_UI_MAX_STRIPS],before_bottom[TEXT_UI_MAX_STRIPS];
 int32_t after_top[TEXT_UI_MAX_STRIPS],after_bottom[TEXT_UI_MAX_STRIPS];
} TextUIPlan;
/* Plan returns no changes on failure. Glyph uses ASCII byte and 8x8 metrics;
 * caller binds the actual current virtual screen and immutable instruction. */
TextUIStatus text_ui_plan(const TextUIState *,const TextUIVirtualScreen *,TextUIOperation,
 int32_t arg1,int32_t arg2,int32_t arg3,TextUIPlan *);
/* Compare all borrowed state and dirty arrays before committing atomically. */
TextUIStatus text_ui_commit(TextUIState *,TextUIVirtualScreen *,const TextUIPlan *);
TextUIStatus text_ui_reset(TextUIState *,const TextUIState *,uint64_t next_epoch);
#endif
