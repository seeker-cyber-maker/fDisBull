/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_OBJECT_INTRINSIC_CALLSITE_H
#define FDISBULL_OBJECT_INTRINSIC_CALLSITE_H
#include "object_visual_intrinsic.h"
#include "full_runtime.h"
typedef struct ObjectIntrinsicCpuCallsite {
 const ScummFullState *full;const ScummState *cpu;const ObjectVisualIntrinsicRequest *request;
 const uint8_t *code;size_t size;unsigned version,dialect;
} ObjectIntrinsicCpuCallsite;
bool object_intrinsic_cpu_validate(const ObjectContextCallsite *,ObjectVisualIntrinsicOperation,void *);
#endif
