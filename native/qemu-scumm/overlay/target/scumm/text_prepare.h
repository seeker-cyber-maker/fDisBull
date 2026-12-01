/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_TEXT_PREPARE_H
#define FDISBULL_SCUMM_TEXT_PREPARE_H
#include "text_print.h"
#include "text_convert.h"
/* Preparation only: no actor dereference, talk, rendering or commit. Caller
 * verifies same-dispatch canonical instruction, resolved actor and live vars. */
typedef struct { TextPrintRequest print;const int32_t *variables;size_t variable_count;uint64_t variable_generation,slot_color_generation;uint8_t platform_profile,game_known,maniac,demo_known,demo,slot_color_before; } TextPrepareRequest;
typedef struct { TextPrintState before,after;uint64_t variable_generation,slot_color_generation;uint8_t slot_color_before,slot_color_after;bool slot_color_assigned,name_authority_used;char name_authority_sha256[65]; } TextPreparePlan;
typedef enum { PREP_READY,PREP_INVALID,PREP_STALE,PREP_PROFILE,PREP_VARIABLE,PREP_BAD_VARIABLE,PREP_VERB,PREP_NAME,PREP_STRING,PREP_CONTROL,PREP_CAPACITY,PREP_BAD_ACTOR } TextPrepareStatus;
typedef bool (*TextPrepareVerify)(const TextPrepareRequest *,void *);
TextPrepareStatus text_prepare_plan(const TextPrintState *,const TextPrepareRequest *,TextPrepareVerify,void *,TextPreparePlan *);
#endif
