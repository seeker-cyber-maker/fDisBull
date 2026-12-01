/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_VERB_COMPLEMENT_CALLSITE_H
#define FDISBULL_VERB_COMPLEMENT_CALLSITE_H
#include "verb_complement.h"
#include "full_runtime.h"
typedef struct VerbComplementCpuCallsite {
 const ScummFullState *full;const ScummState *cpu;const uint8_t *code;size_t size;
 unsigned version,dialect;bool postcommit;uint64_t before_retired;
} VerbComplementCpuCallsite;
bool verb_complement_cpu_validate(const VerbComplementRequest *,void *);
#endif
