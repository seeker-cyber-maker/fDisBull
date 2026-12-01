/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_UI_CATALOG_H
#define FDISBULL_SCUMM_UI_CATALOG_H
#include "qapi/error.h"
#include "qobject/qdict.h"
#include "ui_context.h"
bool scumm_ui_catalog_admit(const QDict *,unsigned version,unsigned dialect,uint64_t epoch,const ScummCameraContext *camera,const char hash[65],ScummUIContext **out,Error **errp);
void scumm_ui_catalog_free(ScummUIContext *);
#endif
