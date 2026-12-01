/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_CAMERA_CONTEXT_H
#define FDISBULL_SCUMM_CAMERA_CONTEXT_H
#include "camera_logic.h"
/* Binding indices are immutable catalog facts; -1 means absent. Values are
 * always read afresh from the authoritative full-runtime variable array. */
typedef struct ScummCameraBindings {
 int32_t position,minimum,maximum,fast,scroll_script;
} ScummCameraBindings;
typedef struct ScummCameraProfile {
 bool room_known,trigger_known,strip_known,strip_count_known,snap_scroll;
 uint8_t room_id;
 int32_t screen_width,room_width,strip_count;
 uint64_t room_generation;
} ScummCameraProfile;
typedef struct ScummCameraContext {
 ScummCameraState current,initial;
 ScummCameraBindings bindings;
 ScummCameraProfile profile;
 uint64_t reset_epoch;
 char catalog_sha256[65];
} ScummCameraContext;
/* Canonical v1 = format byte, epoch LE64, five LE32 signed state fields,
 * three state bytes, and generation LE64 (40 bytes). No pointers/padding. */
#define SCUMM_CAMERA_SNAPSHOT_SIZE 40
bool scumm_camera_context_validate(const ScummCameraContext *,uint32_t variable_count);
bool scumm_camera_context_reset(ScummCameraContext *,uint64_t epoch);
bool scumm_camera_snapshot_encode(const ScummCameraContext *,uint8_t *,size_t);
#endif
