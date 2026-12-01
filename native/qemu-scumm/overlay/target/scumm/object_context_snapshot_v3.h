/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_OBJECT_CONTEXT_SNAPSHOT_V3_H
#define FDISBULL_OBJECT_CONTEXT_SNAPSHOT_V3_H
#include "object_context.h"
/* OCTX v3: same v2 canonical bytes with version=3 and each row appended
 * native-derived class_bits and preposition_byte. No OBCD bytes are exported;
 * copy hashes are freshly computed from current mutable copies. */
size_t object_context_snapshot_v3_size(const ObjectContextRuntime *runtime,size_t table_count);
bool object_context_snapshot_v3_encode(const ObjectContextRuntime *runtime,const uint8_t *owner,const uint8_t *state,
 size_t table_count,FullResourceDigestBytes digest,void *opaque,uint8_t *out,size_t size);
#endif
