/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_V0_BITVARS_CALLSITE_H
#define FDISBULL_V0_BITVARS_CALLSITE_H
#include "v0_bitvars.h"
#include "full_runtime.h"
typedef struct V0BitsCpuCallsite {
 const ScummFullState *full;const ScummState *cpu;const uint8_t *code;size_t size;uint64_t retired;bool postcommit;
} V0BitsCpuCallsite;
bool v0_bits_cpu_validate(const V0BitsRequest *,void *);
#endif
