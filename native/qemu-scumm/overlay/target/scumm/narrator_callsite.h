/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_NARRATOR_CALLSITE_H
#define FDISBULL_NARRATOR_CALLSITE_H
#include "text_callsite.h"
#include "text_prepare.h"
#include "dialog_context.h"
typedef struct NarratorCpuCallsite {
 TextCpuCallsite text;ScummState *cpu;TextPrepareRequest prepare;
 TextPreparePlan prepared;TextUIVirtualScreen *screen;
} NarratorCpuCallsite;
bool narrator_cpu_prepare_verify(const TextPrepareRequest *,void *);
bool narrator_cpu_verify(const NarratorRequest *,void *);
bool narrator_cpu_audio_verify(const AudioTalkRequest *,void *);
#endif
