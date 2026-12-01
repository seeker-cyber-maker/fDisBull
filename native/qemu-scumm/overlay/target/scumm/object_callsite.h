/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_OBJECT_CALLSITE_H
#define FDISBULL_OBJECT_CALLSITE_H
#include "object_context.h"
#include "full_runtime.h"
typedef struct ObjectCpuCallsite {
 unsigned version,dialect;const uint8_t *code;size_t size;
 const ScummFullState *full;uint32_t pc,destination;char catalog_sha256[65];
} ObjectCpuCallsite;
/* Verifies the current immutable source and re-decodes/resolves its exact
 * instruction. This bounded adapter currently admits set-preposition only. */
bool object_cpu_validate_callsite(const ObjectContextCallsite *callsite,void *opaque);
#endif
