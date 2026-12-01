/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ACTOR_V0_ANIMATE_EVENTS_H
#define FDISBULL_ACTOR_V0_ANIMATE_EVENTS_H
#include "actor_v0_animate.h"
#include "transaction.h"
/* Caller invokes for captured READY result only, after revalidating source and
 * staged resource residency. Overflow is observer-only batch accounting. */
bool actor_v0_animate_events(ScummTxnBatch *batch,const ActorV0AnimateResult *result,
 const char catalog_sha256[65],uint32_t resource_view,uint32_t resource_subject,
 const char resource_sha256[65],bool resource_became_resident);
#endif
