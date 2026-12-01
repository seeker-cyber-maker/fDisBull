/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_CAMERA_CATALOG_H
#define FDISBULL_SCUMM_CAMERA_CATALOG_H
#include "qapi/error.h"
#include "qobject/qdict.h"
#include "camera_context.h"
/* Classic only. Room geometry is an explicit initial-model assertion; CPU
 * must bind it to its current room generation before use and invalidate it on
 * room changes. Bound variables and actor facts are read live by the caller. */
bool scumm_camera_catalog_admit(const QDict *,unsigned version,unsigned dialect,
 uint64_t epoch,uint32_t variables,const char hash[65],ScummCameraContext **out,Error **errp);
void scumm_camera_catalog_free(ScummCameraContext *);
#endif
