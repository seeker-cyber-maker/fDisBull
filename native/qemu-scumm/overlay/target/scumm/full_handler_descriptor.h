/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FULL_HANDLER_DESCRIPTOR_H
#define FULL_HANDLER_DESCRIPTOR_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define FULL_HANDLER_DOMAIN_SCALAR    (UINT32_C(1)<<0)
#define FULL_HANDLER_DOMAIN_BITVAR    (UINT32_C(1)<<1)
#define FULL_HANDLER_DOMAIN_OBJECT    (UINT32_C(1)<<2)
#define FULL_HANDLER_DOMAIN_ACTOR     (UINT32_C(1)<<3)
#define FULL_HANDLER_DOMAIN_ROOM      (UINT32_C(1)<<4)
#define FULL_HANDLER_DOMAIN_CAMERA    (UINT32_C(1)<<5)
#define FULL_HANDLER_DOMAIN_SCHEDULER (UINT32_C(1)<<6)
#define FULL_HANDLER_DOMAIN_RESOURCE  (UINT32_C(1)<<7)
#define FULL_HANDLER_DOMAIN_AUDIO     (UINT32_C(1)<<8)
#define FULL_HANDLER_DOMAIN_TEXT_UI   (UINT32_C(1)<<9)
#define FULL_HANDLER_DOMAIN_INPUT     (UINT32_C(1)<<10)
#define FULL_HANDLER_DOMAIN_RANDOM    (UINT32_C(1)<<11)
#define FULL_HANDLER_DOMAIN_CUTSCENE  (UINT32_C(1)<<12)
#define FULL_HANDLER_DOMAIN_WALKBOX   (UINT32_C(1)<<13)
#define FULL_HANDLER_DOMAIN_SAVE      (UINT32_C(1)<<14)
#define FULL_HANDLER_DOMAIN_UNKNOWN   (UINT32_C(1)<<31)

#define FULL_HANDLER_CONTEXT_COMMAND_OBJECT (UINT32_C(1)<<0)
#define FULL_HANDLER_CONTEXT_RESULT_REGISTER (UINT32_C(1)<<1)
#define FULL_HANDLER_CONTEXT_ACTIVE_SCRIPT (UINT32_C(1)<<2)
#define FULL_HANDLER_CONTEXT_ACTOR_TABLE (UINT32_C(1)<<3)
#define FULL_HANDLER_CONTEXT_OBJECT_TABLE (UINT32_C(1)<<4)
#define FULL_HANDLER_CONTEXT_ROOM_CONTEXT (UINT32_C(1)<<5)
#define FULL_HANDLER_CONTEXT_ROOM_GEOMETRY (UINT32_C(1)<<6)
#define FULL_HANDLER_CONTEXT_SCRIPT_SOURCE (UINT32_C(1)<<7)
#define FULL_HANDLER_CONTEXT_RESOURCE_CATALOG (UINT32_C(1)<<8)
#define FULL_HANDLER_CONTEXT_AUDIO_SERVICE (UINT32_C(1)<<9)
#define FULL_HANDLER_CONTEXT_TEXT_STATE (UINT32_C(1)<<10)
#define FULL_HANDLER_CONTEXT_SENTENCE_STATE (UINT32_C(1)<<11)
#define FULL_HANDLER_CONTEXT_PLATFORM (UINT32_C(1)<<12)
#define FULL_HANDLER_CONTEXT_GAME_ID (UINT32_C(1)<<13)
#define FULL_HANDLER_CONTEXT_CUTSCENE_STATE (UINT32_C(1)<<14)
#define FULL_HANDLER_CONTEXT_VARIABLE_COUNT (UINT32_C(1)<<15)
#define FULL_HANDLER_CONTEXT_VIEW_IDENTITY (UINT32_C(1)<<16)
#define FULL_HANDLER_CONTEXT_CALLER (UINT32_C(1)<<17)

enum FullHandlerControlFlow {
    FULL_HANDLER_FLOW_FALLTHROUGH=0, FULL_HANDLER_FLOW_CONDITIONAL,
    FULL_HANDLER_FLOW_BRANCH, FULL_HANDLER_FLOW_YIELD,
    FULL_HANDLER_FLOW_SCRIPT_TERMINATE, FULL_HANDLER_FLOW_SCRIPT_TRANSFER,
    FULL_HANDLER_FLOW_ROOM_TRANSITION, FULL_HANDLER_FLOW_SCRIPT_CALL,
    FULL_HANDLER_FLOW_CONTEXTUAL
};
enum FullHandlerClassification {
    FULL_HANDLER_CLASS_UNREVIEWED=0, FULL_HANDLER_CLASS_SOURCE_POTENTIAL,
    FULL_HANDLER_CLASS_SOURCE_CONTEXTUAL, FULL_HANDLER_CLASS_SOURCE_VARIANT,
    FULL_HANDLER_CLASS_SOURCE_NOOP
};
enum FullHandlerOperandRole {
    FULL_HANDLER_ROLE_UNKNOWN=0, FULL_HANDLER_ROLE_SCALAR_VALUE,
    FULL_HANDLER_ROLE_SCALAR_DEST, FULL_HANDLER_ROLE_ACTOR_ID,
    FULL_HANDLER_ROLE_OBJECT_ID, FULL_HANDLER_ROLE_ROOM_ID,
    FULL_HANDLER_ROLE_SCRIPT_ID, FULL_HANDLER_ROLE_RESOURCE_ID,
    FULL_HANDLER_ROLE_ENUM_VALUE, FULL_HANDLER_ROLE_INLINE_PAYLOAD,
    FULL_HANDLER_ROLE_COMMAND_OBJECT, FULL_HANDLER_ROLE_RESULT_REGISTER,
    FULL_HANDLER_ROLE_OWNER_ID, FULL_HANDLER_ROLE_SUBCOMMAND,
    FULL_HANDLER_ROLE_SLOT_ID
};
enum FullHandlerOperandAccess {
    FULL_HANDLER_ACCESS_NONE=0, FULL_HANDLER_ACCESS_READ,
    FULL_HANDLER_ACCESS_WRITE, FULL_HANDLER_ACCESS_READ_WRITE
};

typedef struct FullHandlerOperand {
    uint8_t arg_index; /* 0xFF means implicit/context operand. */
    uint8_t role;
    uint8_t access;
} FullHandlerOperandRole;

typedef struct FullHandlerDescriptor {
    uint16_t handler_id;
    uint8_t version_mask;
    uint8_t dialect_mask;
    uint8_t classification;
    uint8_t control_flow;
    uint8_t role_count;
    uint8_t reserved;
    uint16_t source_line;
    uint32_t read_domains;
    uint32_t write_domains;
    uint32_t implicit_effect_domains;
    uint32_t capture_candidate_domains;
    uint32_t context_dependencies;
    const char *handler_name;
    const char *source_file;
    const char *source_body_sha256;
    FullHandlerOperandRole roles[8];
} FullHandlerDescriptor;

/* Resolve a source-bound base descriptor plus matching v/dialect/opcode/subop
 * refinements. Returns false unless the opcode belongs to handler_id in the
 * pinned v0/v1/v2 dispatch registry. No runtime-support claim is encoded. */
bool full_handler_descriptor(unsigned version, unsigned dialect,
                             uint16_t handler_id, unsigned opcode,
                             unsigned subop, FullHandlerDescriptor *out);
size_t full_handler_descriptor_count(void);
size_t full_handler_refinement_count(void);
#endif
