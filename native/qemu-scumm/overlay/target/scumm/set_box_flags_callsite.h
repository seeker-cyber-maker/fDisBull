/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SET_BOX_FLAGS_CALLSITE_H
#define FDISBULL_SET_BOX_FLAGS_CALLSITE_H
#include "set_box_flags.h"
#include "full_runtime.h"
typedef struct BoxFlagsCpuCallsite {
 const ScummFullState *full;const ScummState *cpu;const uint8_t *code;size_t size;
 unsigned version,dialect;uint64_t retired;bool postcommit;
} BoxFlagsCpuCallsite;
bool box_flags_cpu_validate(const BoxFlagsRequest *,void *);
#endif
