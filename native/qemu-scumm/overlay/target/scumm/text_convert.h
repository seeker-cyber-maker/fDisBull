/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_TEXT_CONVERT_H
#define FDISBULL_SCUMM_TEXT_CONVERT_H
#include "text_logic.h"
#include <stdbool.h>
/* Off-room parse-string conversion; source/insn authenticity remains the
 * caller's registry/dispatch responsibility. This does not render or speak. */
typedef enum TextConvertStatus { TC_READY,TC_NEEDS_PROFILE,TC_NEEDS_VARIABLE,
 TC_NEEDS_VERB,TC_NEEDS_NAME,TC_NEEDS_STRING,TC_NEEDS_CONTROL,TC_BAD_VARIABLE,TC_INVALID,TC_CAPACITY,TC_BAD_ACTOR,TC_STALE } TextConvertStatus;
typedef TextConvertStatus (*TextConvertExpandName)(const TextLogicToken *,uint8_t *,size_t,size_t *,char [65],void *);
typedef struct TextConvertRequest {TextLogicRequest text;bool plain_conversion_profile;const uint8_t *charset_before;
 const int32_t *variables;size_t variable_count;uint64_t variable_generation;
 TextConvertExpandName expand_name;void *expand_opaque;} TextConvertRequest;
typedef struct TextConvertResult {TextLogicResult source;uint64_t variable_generation;uint8_t charset[512];bool name_authority_used;char name_authority_sha256[65];} TextConvertResult;
/* Output is untouched on every non-ready result. Converted bytes retain the
 * previous 512-byte tail after NUL; tokens 1/2/3 copy FF+control exactly.
 * Control4 reads caller-verified live v1/v2 variables with 14–16
 * indirection and formats signed32 as decimal. Control7 reads consecutive
 * variables directly, emitting low bytes through NUL and stripping @.
 * Controls 5 and 6 delegate to same-dispatch, source-bound verb and actor name authorities;
 * missing name/object authorities and unsupported nested controls stay pending. */
TextConvertStatus text_convert_plan(const TextConvertRequest *,TextConvertResult *);
#endif
