/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "object_owner_query.h"
#include <stddef.h>
#include <string.h>

ObjectOwnerQueryStatus object_owner_query(const ObjectOwnerQueryInput *input,
                                           ObjectOwnerQueryResult *result)
{
    ObjectOwnerQueryResult out;
    int32_t object_id;
    if (!input || !result) return OBJECT_OWNER_QUERY_BAD_CONTEXT;
    memset(&out, 0, sizeof(out));
    out.object_id = input->resolved_object_operand;
    if (input->version > 2) {
        out.status = OBJECT_OWNER_QUERY_UNSUPPORTED;
        *result = out;
        return out.status;
    }
    object_id = input->resolved_object_operand;
    if (input->version == 0 && object_id == 0) {
        if (!input->command_object_known) {
            out.status = OBJECT_OWNER_QUERY_NEEDS_COMMAND_OBJECT;
            out.needs = OBJECT_OWNER_QUERY_NEED_COMMAND_OBJECT;
            *result = out;
            return out.status;
        }
        object_id = input->command_object;
    }
    out.object_id = object_id;
    /* assertRange(0, obj, count-1) rejects a negative ID before the owner
     * vector/count is needed. The upper-bound side still needs that count. */
    if (object_id < 0) {
        out.status = OBJECT_OWNER_QUERY_BAD_OBJECT;
        *result = out;
        return out.status;
    }
    if (!input->owner_table_known) {
        out.status = OBJECT_OWNER_QUERY_NEEDS_OWNER_TABLE;
        out.needs = OBJECT_OWNER_QUERY_NEED_OWNER_TABLE;
        *result = out;
        return out.status;
    }
    if (!input->tables || input->tables->count > UINT16_MAX) {
        out.status = OBJECT_OWNER_QUERY_BAD_CONTEXT;
        *result = out;
        return out.status;
    }
    /* getOwner asserts this range before dereferencing _objectOwnerTable. */
    if (object_id < 0 || (size_t)object_id >= input->tables->count) {
        out.status = OBJECT_OWNER_QUERY_BAD_OBJECT;
        *result = out;
        return out.status;
    }
    if (!input->tables->owner) {
        out.status = OBJECT_OWNER_QUERY_NEEDS_OWNER_TABLE;
        out.needs = OBJECT_OWNER_QUERY_NEED_OWNER_TABLE;
        *result = out;
        return out.status;
    }
    out.owner_value = input->tables->owner[object_id];
    out.status = OBJECT_OWNER_QUERY_VALUE;
    *result = out;
    return out.status;
}
