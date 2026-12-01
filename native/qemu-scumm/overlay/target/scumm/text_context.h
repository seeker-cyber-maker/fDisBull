/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_TEXT_CONTEXT_H
#define FDISBULL_SCUMM_TEXT_CONTEXT_H
#include "text_print.h"
/* Sole owner of private print state. Profile flags describe the admitted
 * baseline, not a per-operation acknowledgement. */
typedef struct TextPrintContext {
 TextPrintState current,initial;uint16_t screen_width;
 bool plain_conversion_profile,enhancements_disabled,translation_disabled;
 char catalog_sha256[65];
} TextPrintContext;
typedef bool (*TextContextHash)(const uint8_t *,size_t,char digest[65],void *);
/* v1 fixed 231 bytes: format; epoch/gen; actor; slot x/y/right; center,
 * overhead,source-present; SHA256(all 512 private charset bytes); then fixed
 * source record (kind/resource-kind, five LE32 source fields, two 64-byte
 * ASCII hashes, instruction/start/size LE32, slot LE16, slot generation LE64).
 * Absent source record is entirely zero. */
#define SCUMM_TEXT_SNAPSHOT_SIZE 231
bool text_context_snapshot_encode(const TextPrintContext *,TextContextHash,void *,uint8_t *,size_t);
bool text_context_reset(TextPrintContext *,uint64_t next_epoch);
#endif
