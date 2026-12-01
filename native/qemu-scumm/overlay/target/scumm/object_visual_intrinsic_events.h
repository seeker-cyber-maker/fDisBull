/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDB_OBJECT_VISUAL_INTRINSIC_EVENTS_H
#define FDB_OBJECT_VISUAL_INTRINSIC_EVENTS_H
#include "object_visual_intrinsic.h"
#include "transaction.h"
/* Prevalidate committed live state before emitting; observer drops do not
 * affect guest semantics. Stage snapshots remain owned by caller. */
bool object_visual_intrinsic_events(ScummTxnBatch *,const ObjectVisualIntrinsicStage *,const char catalog_sha256[65]);
#endif
