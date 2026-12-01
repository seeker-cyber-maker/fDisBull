/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDB_SCUMM_SOURCE_VIEW_H
#define FDB_SCUMM_SOURCE_VIEW_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define SCUMM_VIEW_ID_MAX (UINT32_MAX >> 3)

/* One immutable loader-verified resource can back arbitrarily many code views.
 * IDs are never recycled while translated blocks may refer to them. */
typedef struct ScummViewResource {
 const uint8_t *bytes;
 uint32_t size, id, guest_base;
 uint8_t kind, version, dialect;
 char sha256[65];
} ScummViewResource;
typedef struct ScummCodeView {
 const ScummViewResource *resource;
 uint32_t body_offset, body_size, entry_pc, object_id, entry_id;
 uint8_t source_kind, object_kind;
 char body_sha256[65];
} ScummCodeView;
typedef struct ScummViewRegistry {
 ScummCodeView *views;
 uint32_t capacity, count;
} ScummViewRegistry;
/* The loader is responsible for hashing immutable bytes and supplying their
 * verified resource/body digests. The registry binds identity and bounds. */
bool scumm_view_intern(ScummViewRegistry *registry, const ScummCodeView *view,
                       uint32_t *id);
const ScummCodeView *scumm_view_get(const ScummViewRegistry *registry, uint32_t id);
bool scumm_view_tb_flags(uint32_t id, unsigned mask, bool events3, uint32_t *flags);
bool scumm_view_read(const ScummCodeView *view, uint32_t pc, size_t size,
                     const uint8_t **bytes);
#endif
