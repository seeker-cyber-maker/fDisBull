/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_TEXT_LOGIC_H
#define FDISBULL_SCUMM_TEXT_LOGIC_H
#include <stddef.h>
#include <stdint.h>

typedef enum TextLogicStatus { TEXT_LOGIC_OK, TEXT_LOGIC_INVALID, TEXT_LOGIC_TRUNCATED,
    TEXT_LOGIC_CAPACITY, TEXT_LOGIC_UNSUPPORTED } TextLogicStatus;
typedef enum TextLogicDialect { TEXT_CLASSIC, TEXT_NES, TEXT_C64 } TextLogicDialect;
typedef enum TextLogicFormat { TEXT_PARSE_STRING, TEXT_RESOURCE_STRING } TextLogicFormat;
typedef enum TextLogicTokenKind { TEXT_LITERAL, TEXT_CONTROL } TextLogicTokenKind;
typedef struct TextLogicSource {
    uint8_t kind, resource_kind; uint32_t id, resource_id, entry_id, body_offset, body_size;
    char code_sha256[65], resource_sha256[65];
} TextLogicSource;
typedef struct TextLogicToken {
    TextLogicTokenKind kind; uint32_t offset, size;
    uint8_t value, argument, argument2, argument_count, append_space;
} TextLogicToken;
typedef struct TextLogicRequest {
    TextLogicSource source; unsigned version; TextLogicDialect dialect; TextLogicFormat format;
    const uint8_t *bytes; size_t size, start; uint32_t instruction_pc;
} TextLogicRequest;
typedef struct TextLogicResult {
    TextLogicSource source; unsigned version; TextLogicDialect dialect; TextLogicFormat format;
    uint32_t instruction_pc, start, encoded_size, next_pc; size_t token_count, expanded_size;
    /* A source-bound presentation request, not a display acknowledgement. */
    uint8_t presentation_pending;
} TextLogicResult;
/* Bounded two-pass scan. Caller supplies immutable bytes and independently
 * verifies their hash against source. Output/result are unchanged on error.
 * Encoded span includes its terminator; token extents are source-relative. */
TextLogicStatus text_logic_scan(const TextLogicRequest *request, TextLogicToken *tokens,
                               size_t capacity, TextLogicResult *result);
#endif
