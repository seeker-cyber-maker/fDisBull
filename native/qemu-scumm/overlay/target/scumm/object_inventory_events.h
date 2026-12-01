/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_OBJECT_INVENTORY_EVENTS_H
#define FDISBULL_SCUMM_OBJECT_INVENTORY_EVENTS_H
#include "object_inventory_headless.h"
#include "transaction.h"
/* Called after a successful apply, while stage-owned snapshots remain live.
 * Validation precedes all journal changes. Copy hash covers current copied
 * bytes; raw room identity remains separate provenance. */
bool object_inventory_events(ScummTxnBatch *,const ObjectInventoryHeadlessStage *,
 const ObjectContextRuntime *,const ObjectInventoryHeadlessUI *,
 const char catalog_sha256[65],const char copy_sha256[65]);
#endif
