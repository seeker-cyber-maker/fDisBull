/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ROOM_CONTINUATION_CALLSITE_H
#define FDISBULL_ROOM_CONTINUATION_CALLSITE_H
#include "full_runtime.h"
typedef struct {const ScummFullState *full;const ScummState *cpu;const uint8_t *code;size_t size;unsigned version,dialect;bool beginning;} RoomContinuationCpu;
bool room_continuation_capture(const RoomContinuationCpu *,RoomContinuationIdentity *);
bool room_continuation_cpu_verify(const RoomContinuationIdentity *,void *);
#endif
