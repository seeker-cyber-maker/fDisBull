/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "full_resource_logic.h"
#include <string.h>

static int identity_equal(const FullResourceIdentity *a,
                          const FullResourceIdentity *b) {
    return a->view_id == b->view_id && a->generation == b->generation &&
           memcmp(a->sha256, b->sha256, FULL_RESOURCE_SHA256_SIZE) == 0;
}

static void result_init(FullResourceResult *r, uint32_t kind, int32_t id,
                        const FullResourceIdentity *identity,
                        enum FullResourceStatus status) {
    memset(r, 0, sizeof(*r));
    r->status = (uint8_t)status;
    r->kind = kind;
    r->id = id;
    if (identity)
        r->identity = *identity;
}

static void add_delta(FullResourceResult *r, uint8_t field,
                      uint8_t before, uint8_t after) {
    FullResourceDelta *d;
    if (before == after || r->delta_count >= 2)
        return;
    d = &r->deltas[r->delta_count++];
    d->field = field;
    d->before = before;
    d->after = after;
}

static int resolve_routine(uint8_t selector, uint32_t *kind,
                           uint8_t *operation) {
    unsigned type_code = selector >> 4;
    unsigned op_code = selector & 0x0f;
    if (op_code == 0) {
        *kind = FULL_RESOURCE_INVALID;
        *operation = FULL_RESOURCE_OP_ROUTINE;
        return 0;
    }
    switch (type_code) {
    case 2: *kind = FULL_RESOURCE_COSTUME; break;
    case 3: *kind = FULL_RESOURCE_ROOM; break;
    case 5: *kind = FULL_RESOURCE_SCRIPT; break;
    case 6: *kind = FULL_RESOURCE_SOUND; break;
    default:
        *kind = FULL_RESOURCE_INVALID;
        *operation = FULL_RESOURCE_OP_ROUTINE;
        return 0;
    }
    if (op_code == 1)
        *operation = FULL_RESOURCE_OP_LOAD;
    else if (op_code & 1)
        *operation = FULL_RESOURCE_OP_LOCK;
    else
        *operation = FULL_RESOURCE_OP_UNLOCK;
    return 1;
}

static FullResourceEntry *find_entry(FullResourceEntry *catalog, size_t count,
                                     uint32_t kind, int32_t id,
                                     int *ambiguous) {
    size_t i;
    FullResourceEntry *found = NULL;
    for (i = 0; i < count; ++i)
        if (catalog[i].kind == kind && catalog[i].id == id) {
            if (found) {
                *ambiguous = 1;
                return NULL;
            }
            found = &catalog[i];
        }
    return found;
}

enum FullResourceStatus full_resource_apply(FullResourceCatalog *catalog,
    const FullResourceRequest *request,
    FullResourceResult *result) {
    uint32_t kind;
    uint8_t operation;
    uint16_t effective_id;
    int ambiguous = 0;
    FullResourceEntry *entry;

    if (!result)
        return FULL_RESOURCE_BAD_OPERATION;
    result_init(result, FULL_RESOURCE_INVALID, 0, NULL, FULL_RESOURCE_BAD_OPERATION);
    if (!request || !catalog || (!catalog->entries && catalog->entry_count))
        return FULL_RESOURCE_BAD_OPERATION;
    if (request->version > 2)
        return result->status = FULL_RESOURCE_UNSUPPORTED_VERSION;
    if (request->dialect > FULL_RESOURCE_C64)
        return result->status = FULL_RESOURCE_BAD_DIALECT;

    kind = request->explicit_kind;
    operation = request->op;
    if (request->op == FULL_RESOURCE_OP_ROUTINE) {
        if (request->version < 1)
            return result->status = FULL_RESOURCE_BAD_OPERATION;
        if (!resolve_routine(request->subcommand, &kind, &operation)) {
            enum FullResourceStatus st = (request->subcommand & 0x0f) == 0 ?
                FULL_RESOURCE_SOURCE_NOOP_ZERO_SELECTOR :
                FULL_RESOURCE_SOURCE_NOOP_UNSUPPORTED_TYPE;
            result_init(result, kind, request->resolved_id, NULL, st);
            return st;
        }
        if (request->version == 2 && request->game_is_maniac &&
            request->active_script_is_9 && kind == FULL_RESOURCE_SOUND &&
            request->resolved_id == 1) {
            result_init(result, kind, 1, NULL,
                        FULL_RESOURCE_SOURCE_NOOP_MANIAC_DEMO_SOUND);
            return FULL_RESOURCE_SOURCE_NOOP_MANIAC_DEMO_SOUND;
        }
    } else if (request->op == FULL_RESOURCE_OP_LOAD ||
               request->op == FULL_RESOURCE_OP_LOCK ||
               request->op == FULL_RESOURCE_OP_UNLOCK) {
        if (request->version != 0)
            return result->status = FULL_RESOURCE_BAD_OPERATION;
        operation = request->op;
    } else if (request->op == FULL_RESOURCE_OP_NUKE) {
        return result->status = FULL_RESOURCE_BAD_OPERATION;
    } else {
        return result->status = FULL_RESOURCE_BAD_OPERATION;
    }

    if (kind < FULL_RESOURCE_ROOM || kind > FULL_RESOURCE_SOUND)
        return result->status = FULL_RESOURCE_BAD_OPERATION;
    /* ResId is uint16; the original C++ call boundary converts the resolved
     * int here. Keep the original int above for the Maniac special-case test. */
    effective_id = (uint16_t)request->resolved_id;
    if (kind == FULL_RESOURCE_ROOM && effective_id > 0x7f)
        if (operation == FULL_RESOURCE_OP_LOAD)
            return result->status = FULL_RESOURCE_ROOM_MAPPING_REQUIRED;
    result_init(result, kind, effective_id, NULL, FULL_RESOURCE_NO_CHANGE);

    /* ensureResourceLoaded returns before indexing for ID zero on these types.
     * Lock/unlock still validate and mutate resource zero when it exists. */
    if (operation == FULL_RESOURCE_OP_LOAD && effective_id == 0) {
        result->status = FULL_RESOURCE_SOURCE_NOOP_ZERO_ID;
        return (enum FullResourceStatus)result->status;
    }
    if (catalog->bounds_known[kind] &&
        effective_id >= catalog->resource_count[kind]) {
        if (operation == FULL_RESOURCE_OP_LOAD)
            return result->status = FULL_RESOURCE_SOURCE_LOAD_INVALID_INDEX;
        return result->status = FULL_RESOURCE_SOURCE_LOCK_INVALID_INDEX_NOOP;
    }
    entry = find_entry(catalog->entries, catalog->entry_count, kind, effective_id,
                       &ambiguous);
    if (ambiguous)
        return result->status = FULL_RESOURCE_AMBIGUOUS_CATALOG;
    if (!entry) {
        if (catalog->bounds_known[kind] && catalog->entries_complete[kind])
            return result->status = FULL_RESOURCE_CATALOG_INCONSISTENT;
        return result->status = FULL_RESOURCE_CATALOG_CONTEXT_MISSING;
    }
    if (entry->backing > FULL_RESOURCE_BACKING_BYTES_UNAVAILABLE ||
        entry->resident > 1 || entry->locked > 1)
        return result->status = FULL_RESOURCE_BAD_OPERATION;
    result->identity = entry->identity;
    if (request->identity_is_bound &&
        !identity_equal(&entry->identity, &request->expected_identity))
        return result->status = FULL_RESOURCE_BAD_IDENTITY;

    if (operation == FULL_RESOURCE_OP_LOAD) {
        if (entry->resident) {
            result->status = FULL_RESOURCE_ALREADY_RESIDENT;
            return (enum FullResourceStatus)result->status;
        }
        if (entry->backing == FULL_RESOURCE_BACKING_NO_OFFSET) {
            result->status = FULL_RESOURCE_NO_RESOURCE_OFFSET;
            return (enum FullResourceStatus)result->status;
        }
        if (entry->backing != FULL_RESOURCE_BACKING_AVAILABLE)
            return result->status = FULL_RESOURCE_BACKING_UNAVAILABLE;
        add_delta(result, FULL_RESOURCE_DELTA_RESIDENT, 0, 1);
        entry->resident = 1;
        result->status = FULL_RESOURCE_OK;
        return FULL_RESOURCE_OK;
    }
    if (operation == FULL_RESOURCE_OP_LOCK || operation == FULL_RESOURCE_OP_UNLOCK) {
        uint8_t after = operation == FULL_RESOURCE_OP_LOCK ? 1 : 0;
        add_delta(result, FULL_RESOURCE_DELTA_LOCKED, entry->locked, after);
        entry->locked = after;
        result->status = result->delta_count ? FULL_RESOURCE_OK : FULL_RESOURCE_NO_CHANGE;
        return (enum FullResourceStatus)result->status;
    }
    return result->status = FULL_RESOURCE_BAD_OPERATION;
}

enum FullResourceStatus full_resource_nuke(FullResourceEntry *entry,
    const FullResourceIdentity *expected, FullResourceResult *result) {
    if (!result)
        return FULL_RESOURCE_BAD_OPERATION;
    result_init(result, entry ? entry->kind : FULL_RESOURCE_INVALID,
                entry ? entry->id : 0, entry ? &entry->identity : NULL,
                FULL_RESOURCE_BAD_OPERATION);
    if (!entry || !expected)
        return result->status = FULL_RESOURCE_BAD_OPERATION;
    if (!identity_equal(&entry->identity, expected))
        return result->status = FULL_RESOURCE_BAD_IDENTITY;
    if (!entry->resident)
        return result->status = FULL_RESOURCE_NO_CHANGE;
    add_delta(result, FULL_RESOURCE_DELTA_RESIDENT, entry->resident, 0);
    add_delta(result, FULL_RESOURCE_DELTA_LOCKED, entry->locked, 0);
    entry->resident = 0;
    entry->locked = 0;
    result->status = FULL_RESOURCE_OK;
    return FULL_RESOURCE_OK;
}
