/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDB_SCUMM_OBJECT_OWNER_QUERY_H
#define FDB_SCUMM_OBJECT_OWNER_QUERY_H
#include <stdbool.h>
#include <stdint.h>
#include "object_logic.h"

typedef enum ObjectOwnerQueryStatus {
    OBJECT_OWNER_QUERY_VALUE = 0,
    OBJECT_OWNER_QUERY_NEEDS_COMMAND_OBJECT,
    OBJECT_OWNER_QUERY_NEEDS_OWNER_TABLE,
    OBJECT_OWNER_QUERY_BAD_OBJECT,
    OBJECT_OWNER_QUERY_BAD_CONTEXT,
    OBJECT_OWNER_QUERY_UNSUPPORTED
} ObjectOwnerQueryStatus;

typedef struct ObjectOwnerQueryInput {
    unsigned version;                 /* early v0/v1/v2 source profile */
    int32_t resolved_object_operand;  /* already decoded and fully resolved */
    bool command_object_known;        /* consulted only by v0 operand zero */
    int32_t command_object;           /* source _cmdObject, untyped integer */
    bool owner_table_known;           /* borrowed ObjectLogicTables is authoritative */
    const ObjectLogicTables *tables;  /* no table copy or second owner authority */
} ObjectOwnerQueryInput;

typedef struct ObjectOwnerQueryResult {
    ObjectOwnerQueryStatus status;
    int32_t object_id;                /* exact index passed to getOwner */
    int32_t owner_value;               /* byte promoted to int on success */
    uint32_t needs;
} ObjectOwnerQueryResult;

enum ObjectOwnerQueryNeed {
    OBJECT_OWNER_QUERY_NEED_COMMAND_OBJECT = 1u << 0,
    OBJECT_OWNER_QUERY_NEED_OWNER_TABLE = 1u << 1
};

/* Source-equivalent `getOwner(id)` lookup for v0/v1/v2 handlers.
 * This reads the caller's authoritative owner vector and never mutates it or
 * writes the script result variable. Destination validation/writing remains a
 * separate canonical CPU responsibility. The canonical decoder/resolver must
 * supply the complete signed object operand; this helper never narrows it.
 */
ObjectOwnerQueryStatus object_owner_query(const ObjectOwnerQueryInput *input,
                                           ObjectOwnerQueryResult *result);
#endif
