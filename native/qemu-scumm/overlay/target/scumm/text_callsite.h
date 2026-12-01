/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_TEXT_CALLSITE_H
#define FDISBULL_SCUMM_TEXT_CALLSITE_H
#include "full_runtime.h"
#include "text_print.h"
typedef struct TextCpuCallsite {
 ScummFullState *full;const uint8_t *code;size_t size;uint32_t pc;
 unsigned version,dialect;
} TextCpuCallsite;
bool text_source_from_view(const ScummCodeView *,uint32_t,TextLogicSource *);
bool text_cpu_validate_base(const TextPrintRequest *,void *);
bool text_cpu_validate_callsite(const TextPrintRequest *,void *);
#endif
