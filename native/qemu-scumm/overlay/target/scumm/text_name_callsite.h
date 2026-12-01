/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_TEXT_NAME_CALLSITE_H
#define FDISBULL_TEXT_NAME_CALLSITE_H
#include "text_callsite.h"
#include "text_convert.h"
typedef struct TextNameCpuContext {
 TextCpuCallsite callsite;ScummState *cpu;const TextPrintRequest *request;
 const ScummViewRegistry *registry;
 bool (*digest)(const uint8_t *,size_t,char [65],void *);void *digest_opaque;
} TextNameCpuContext;
TextConvertStatus text_cpu_expand_name(const TextLogicToken *,uint8_t *,size_t,size_t *,char [65],void *);
#endif
