/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ACTOR_ELEVATION_CALLSITE_H
#define FDISBULL_ACTOR_ELEVATION_CALLSITE_H
#include "actor_elevation_context.h"
#include "full_runtime.h"
typedef struct ActorElevationCpuCallsite {
 const ScummFullState *full; const ScummState *cpu;
 const uint8_t *code; size_t size; unsigned version,dialect;
} ActorElevationCpuCallsite;
bool actor_elevation_cpu_validate(const ActorElevationRequest *,void *);
#endif
