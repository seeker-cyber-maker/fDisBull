/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ACTOR_VISIBLE_EVENTS_H
#define FDISBULL_ACTOR_VISIBLE_EVENTS_H
#include "actor_visible_pipeline.h"
#include "transaction.h"
/* Only call after successful staged operation and when SCENE was enabled.
 * Caller authenticates catalog and raw resource identity and reports whether
 * the staged ensureResourceLoaded changed residency. This emits into the
 * observer batch: capacity loss is counted by scumm_txn_change. */
bool actor_visible_events(ScummTxnBatch *batch,const ActorVisiblePipelineResult *result,
 unsigned actor,const char catalog_sha256[65],uint32_t resource_view,uint32_t resource_subject,
 const char resource_sha256[65],bool resource_became_resident);
#endif
