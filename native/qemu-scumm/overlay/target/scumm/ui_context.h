/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_UI_CONTEXT_H
#define FDISBULL_SCUMM_UI_CONTEXT_H
#include "object_inventory_headless.h"
#include "camera_context.h"
/* One owner for mutable UI: inventory, camera and sentence operations all use
 * this sidecar. classic_hidden_profile is declared capability, not current
 * visibility: callers must check the live ScummRuntime and verb/variable state. */
typedef struct ScummUIContext {
 ObjectInventoryHeadlessUI ui;
 bool classic_hidden_profile;
 char catalog_sha256[65];
} ScummUIContext;
/* v1: format, profile, background bytes; epoch/gen LE64; strip count/start/end
 * LE16; queue/redraw/strip-redraw LE32; mouse signed LE32; dirty bytes. */
/* Viewport sidecar values are a checked mirror of canonical camera X; they
 * must be updated atomically with the camera and revalidated before use. */
bool scumm_ui_viewport_matches(const ScummUIContext *,const ScummCameraContext *);
size_t scumm_ui_snapshot_size(const ScummUIContext *);
bool scumm_ui_snapshot_encode(const ScummUIContext *,uint8_t *,size_t);
#endif
