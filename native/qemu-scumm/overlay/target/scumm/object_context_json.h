/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_OBJECT_CONTEXT_JSON_H
#define FDISBULL_OBJECT_CONTEXT_JSON_H
#include "object_context_snapshot_v3.h"
typedef struct ObjectContextCheckpoint {uint64_t epoch,control_generation,retired;uint32_t pc,view_id;} ObjectContextCheckpoint;
/* Returns g_free-owned JSON; digest callback must compute genuine SHA-256.
 * Semantic fields and copy hash come from the exact encoded snapshot; no
 * mutable OBCD bytes are returned. Caller enforces stopped/checkpoint state. */
char *object_context_json(const ObjectContextRuntime *runtime,const uint8_t *owner,const uint8_t *state,size_t table_count,
 ObjectContextCheckpoint checkpoint,FullResourceDigestBytes digest,void *opaque);
#endif
