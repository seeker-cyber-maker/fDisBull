/* SPDX-License-Identifier: GPL-2.0-or-later */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "early.h"
#include "full_runtime.h"
#include "handler_registry.h"
#include "object_owner_query.h"

static unsigned checks;
#define CHECK(x) do { checks++; assert(x); } while (0)

static void decode_resolved(unsigned version, int variable, int32_t operand,
                            unsigned destination, uint32_t variable_index,
                            int32_t *vars, ScummFullState *full,
                            ScummInsn *insn, int32_t *resolved)
{
    uint8_t code[128] = {0};
    unsigned opcode = version == 0 ? (variable ? 0xf3 : 0x73) : (variable ? 0x90 : 0x10);
    code[0] = (uint8_t)opcode;
    code[1] = (uint8_t)destination; /* getResultPos destination precedes getter operand */
    if (variable) {
        CHECK(variable_index < full->variable_count);
        vars[variable_index] = operand;
        code[2] = (uint8_t)variable_index;
    } else if (version == 0) {
        code[2] = (uint8_t)operand;
    } else {
        code[2] = (uint8_t)operand;
        code[3] = (uint8_t)((uint32_t)operand >> 8);
    }
    CHECK(scumm_full_decode(version, SCUMM_DIALECT_CLASSIC, code, sizeof(code), 0, full, insn));
    CHECK(insn->handler_id == (version == 0 ? SCUMM_HANDLER_O_GETOBJECTOWNER : SCUMM_HANDLER_O5_GETOBJECTOWNER));
    CHECK(insn->count == 2);
    CHECK(insn->arg[0].kind == S_DEST && insn->arg[0].width == 1 && insn->arg[0].value == destination);
    CHECK(insn->arg[1].kind == (variable ? S_VAR : S_IMM));
    CHECK(insn->arg[1].width == (variable || version == 0 ? 1 : 2));
    CHECK(scumm_full_resolve(version, full, &insn->arg[1], resolved));
}

static ObjectOwnerQueryStatus query(unsigned version, int32_t operand,
                                    bool command_known, int32_t command,
                                    bool table_known, const ObjectLogicTables *tables,
                                    ObjectOwnerQueryResult *result)
{
    ObjectOwnerQueryInput input = {version, operand, command_known, command, table_known, tables};
    return object_owner_query(&input, result);
}

int main(void)
{
    uint8_t owners[300], owner_before[300], large_owners[65535], states[300] = {0}, state_before[300];
    int32_t vars[256] = {0};
    ScummFullState full = {0};
    ObjectLogicTables tables = {owners, states, 300};
    ObjectLogicTables v0_small = {owners, states, 256};
    ObjectOwnerQueryResult got;
    ScummInsn insn;
    int32_t resolved;
    for (unsigned i = 0; i < 300; i++) owners[i] = (uint8_t)(i ^ 0xa5u);
    memcpy(owner_before, owners, sizeof(owners));
    memcpy(state_before, states, sizeof(states));
    full.vars = vars; full.variable_count = 256;

    /* Actual canonical decode proves arg[0] is the result destination and
     * arg[1] is the object ID; the helper reads object 5, never destination 17. */
    for (unsigned version = 1; version <= 2; version++) {
        decode_resolved(version, 0, 5, 17, 0, vars, &full, &insn, &resolved);
        CHECK(resolved == 5);
        CHECK(query(version, resolved, false, 0, true, &tables, &got) == OBJECT_OWNER_QUERY_VALUE);
        CHECK(got.object_id == 5 && got.owner_value == owners[5]);
        CHECK(vars[17] == 0);
        decode_resolved(version, 0, 0, 17, 0, vars, &full, &insn, &resolved);
        CHECK(query(version, resolved, false, 0, true, &tables, &got) == OBJECT_OWNER_QUERY_VALUE);
        CHECK(got.object_id == 0 && got.owner_value == owners[0]); /* v1/v2 do not use command fallback */
        decode_resolved(version, 0, 299, 17, 0, vars, &full, &insn, &resolved);
        CHECK(query(version, resolved, false, 0, true, &tables, &got) == OBJECT_OWNER_QUERY_VALUE);
        CHECK(got.owner_value == owners[299]);
        decode_resolved(version, 0, 300, 17, 0, vars, &full, &insn, &resolved);
        CHECK(query(version, resolved, false, 0, true, &tables, &got) == OBJECT_OWNER_QUERY_BAD_OBJECT);
        decode_resolved(version, 0, -1, 17, 0, vars, &full, &insn, &resolved);
        CHECK(resolved == -1 && query(version, resolved, false, 0, true, &tables, &got) == OBJECT_OWNER_QUERY_BAD_OBJECT);
        decode_resolved(version, 1, 257, 17, 7, vars, &full, &insn, &resolved);
        CHECK(resolved == 257 && query(version, resolved, false, 0, true, &tables, &got) == OBJECT_OWNER_QUERY_VALUE);
        CHECK(got.object_id == 257 && got.owner_value == owners[257]);
        decode_resolved(version, 1, -1, 17, 7, vars, &full, &insn, &resolved);
        CHECK(resolved == -1 && query(version, resolved, false, 0, true, &tables, &got) == OBJECT_OWNER_QUERY_BAD_OBJECT);
        decode_resolved(version, 1, 65536, 17, 7, vars, &full, &insn, &resolved);
        CHECK(resolved == 65536 && query(version, resolved, false, 0, true, &tables, &got) == OBJECT_OWNER_QUERY_BAD_OBJECT);
    }
    /* v1/v2 readVar remaps special indices 14..16 through the current vars. */
    vars[9] = 9;
    decode_resolved(1, 1, 9, 17, 14, vars, &full, &insn, &resolved);
    CHECK(resolved == 9 && query(1, resolved, false, 0, true, &tables, &got) == OBJECT_OWNER_QUERY_VALUE);
    CHECK(got.owner_value == owners[9]);

    /* v0's word getter is overridden to the byte form, but resolved variables
     * remain full signed ints. Direct zero uses _cmdObject; typed IDs are not decoded. */
    decode_resolved(0, 0, 5, 17, 0, vars, &full, &insn, &resolved);
    CHECK(query(0, resolved, false, 0, true, &tables, &got) == OBJECT_OWNER_QUERY_VALUE);
    CHECK(got.object_id == 5 && got.owner_value == owners[5]);
    decode_resolved(0, 0, 0, 17, 0, vars, &full, &insn, &resolved);
    CHECK(query(0, resolved, true, 9, true, &tables, &got) == OBJECT_OWNER_QUERY_VALUE);
    CHECK(got.object_id == 9 && got.owner_value == owners[9]);
    CHECK(query(0, resolved, true, 0, true, &tables, &got) == OBJECT_OWNER_QUERY_VALUE);
    CHECK(got.object_id == 0 && got.owner_value == owners[0]);
    CHECK(query(0, resolved, false, 0, false, NULL, &got) == OBJECT_OWNER_QUERY_NEEDS_COMMAND_OBJECT);
    CHECK(got.needs == OBJECT_OWNER_QUERY_NEED_COMMAND_OBJECT);
    CHECK(query(0, resolved, true, 9, false, NULL, &got) == OBJECT_OWNER_QUERY_NEEDS_OWNER_TABLE);
    decode_resolved(0, 1, 257, 17, 7, vars, &full, &insn, &resolved);
    CHECK(resolved == 257 && query(0, resolved, true, 9, true, &v0_small, &got) == OBJECT_OWNER_QUERY_BAD_OBJECT);
    decode_resolved(0, 1, 513, 17, 7, vars, &full, &insn, &resolved);
    CHECK(resolved == 513 && query(0, resolved, true, 9, true, &v0_small, &got) == OBJECT_OWNER_QUERY_BAD_OBJECT);

    /* Bound lookup and data availability are distinct; range assertion precedes table dereference. */
    CHECK(query(2, -1, false, 0, false, NULL, &got) == OBJECT_OWNER_QUERY_BAD_OBJECT);
    CHECK(query(0, 0, true, -1, false, NULL, &got) == OBJECT_OWNER_QUERY_BAD_OBJECT);
    CHECK(query(0, 0, false, 0, false, NULL, &got) == OBJECT_OWNER_QUERY_NEEDS_COMMAND_OBJECT);
    CHECK(query(2, 3, false, 0, false, NULL, &got) == OBJECT_OWNER_QUERY_NEEDS_OWNER_TABLE);
    CHECK(query(2, 300, false, 0, true, &tables, &got) == OBJECT_OWNER_QUERY_BAD_OBJECT);
    ObjectLogicTables missing_data = {NULL, NULL, 300};
    CHECK(query(2, 300, false, 0, true, &missing_data, &got) == OBJECT_OWNER_QUERY_BAD_OBJECT);
    CHECK(query(2, 3, false, 0, true, &missing_data, &got) == OBJECT_OWNER_QUERY_NEEDS_OWNER_TABLE);
    CHECK(got.needs == OBJECT_OWNER_QUERY_NEED_OWNER_TABLE);
    ObjectLogicTables empty = {NULL, NULL, 0};
    CHECK(query(2, 0, false, 0, true, &empty, &got) == OBJECT_OWNER_QUERY_BAD_OBJECT);
    ObjectLogicTables too_large = {owners, states, 65536};
    CHECK(query(2, 0, false, 0, true, &too_large, &got) == OBJECT_OWNER_QUERY_BAD_CONTEXT);
    CHECK(query(3, 0, false, 0, false, NULL, &got) == OBJECT_OWNER_QUERY_UNSUPPORTED);

    /* Source table counts are uint16. Index 65534 can be valid; 65535 is not.
     * A wide variable carries that ID without byte/word narrowing. */
    for (unsigned i = 0; i < 65535; i++) large_owners[i] = (uint8_t)(i ^ 0x5au);
    ObjectLogicTables large = {large_owners, NULL, 65535};
    decode_resolved(2, 1, 65534, 17, 7, vars, &full, &insn, &resolved);
    CHECK(query(2, resolved, false, 0, true, &large, &got) == OBJECT_OWNER_QUERY_VALUE);
    CHECK(got.owner_value == large_owners[65534]);
    decode_resolved(2, 1, 65535, 17, 7, vars, &full, &insn, &resolved);
    CHECK(query(2, resolved, false, 0, true, &large, &got) == OBJECT_OWNER_QUERY_BAD_OBJECT);
    decode_resolved(2, 0, 65534, 17, 0, vars, &full, &insn, &resolved);
    CHECK(resolved == -2 && query(2, resolved, false, 0, true, &large, &got) == OBJECT_OWNER_QUERY_BAD_OBJECT);

    CHECK(memcmp(owners, owner_before, sizeof(owners)) == 0);
    CHECK(memcmp(states, state_before, sizeof(states)) == 0);
    printf("object owner query checks: %u\n", checks);
    return 0;
}
