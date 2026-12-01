/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FULL_RESOURCE_LOGIC_H
#define FULL_RESOURCE_LOGIC_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define FULL_RESOURCE_SHA256_SIZE 32u

enum FullResourceKind {
    FULL_RESOURCE_INVALID=0,
    FULL_RESOURCE_ROOM=1,
    FULL_RESOURCE_SCRIPT=2,
    FULL_RESOURCE_COSTUME=3,
    FULL_RESOURCE_SOUND=4
};
enum FullResourceDialect { FULL_RESOURCE_CLASSIC=0, FULL_RESOURCE_NES=1, FULL_RESOURCE_C64=2 };
enum FullResourceBacking {
    FULL_RESOURCE_BACKING_AVAILABLE=0,
    FULL_RESOURCE_BACKING_NO_OFFSET,
    FULL_RESOURCE_BACKING_BYTES_UNAVAILABLE
};
enum FullResourceOp {
    FULL_RESOURCE_OP_LOAD=0,
    FULL_RESOURCE_OP_LOCK,
    FULL_RESOURCE_OP_UNLOCK,
    FULL_RESOURCE_OP_ROUTINE,
    FULL_RESOURCE_OP_NUKE
};
enum FullResourceStatus {
    FULL_RESOURCE_OK=0,
    FULL_RESOURCE_NO_CHANGE,
    FULL_RESOURCE_ALREADY_RESIDENT,
    FULL_RESOURCE_SOURCE_NOOP_ZERO_ID,
    FULL_RESOURCE_SOURCE_NOOP_ZERO_SELECTOR,
    FULL_RESOURCE_SOURCE_NOOP_UNSUPPORTED_TYPE,
    FULL_RESOURCE_SOURCE_NOOP_MANIAC_DEMO_SOUND,
    FULL_RESOURCE_NO_RESOURCE_OFFSET,
    FULL_RESOURCE_INDEX_NOT_FOUND,
    FULL_RESOURCE_BACKING_UNAVAILABLE,
    FULL_RESOURCE_UNSUPPORTED_VERSION,
    FULL_RESOURCE_BAD_DIALECT,
    FULL_RESOURCE_BAD_OPERATION,
    FULL_RESOURCE_BAD_ID,
    FULL_RESOURCE_BAD_IDENTITY,
    FULL_RESOURCE_ROOM_MAPPING_REQUIRED,
    FULL_RESOURCE_CAPACITY,
    FULL_RESOURCE_AMBIGUOUS_CATALOG,
    FULL_RESOURCE_SOURCE_LOAD_INVALID_INDEX,
    FULL_RESOURCE_SOURCE_LOCK_INVALID_INDEX_NOOP,
    FULL_RESOURCE_CATALOG_CONTEXT_MISSING,
    FULL_RESOURCE_CATALOG_INCONSISTENT,
    FULL_RESOURCE_ACTIVE_SCRIPT_CONTEXT_MISSING
};
enum FullResourceDeltaField {
    FULL_RESOURCE_DELTA_NONE=0,
    FULL_RESOURCE_DELTA_RESIDENT=1,
    FULL_RESOURCE_DELTA_LOCKED=2
};

typedef struct FullResourceIdentity {
    uint64_t view_id;
    uint64_t generation;
    uint8_t sha256[FULL_RESOURCE_SHA256_SIZE];
} FullResourceIdentity;

typedef struct FullResourceEntry {
    uint32_t kind;
    int32_t id;
    FullResourceIdentity identity;
    uint8_t backing;
    uint8_t resident;
    uint8_t locked;
    const uint8_t *bytes; /* immutable source bytes; never changed by logic */
    uint32_t size;
    uint8_t initial_resident;
    uint8_t initial_locked;
} FullResourceEntry;

/* Catalog table sizes establish whether a missing row is known invalid or
 * merely absent from a sparse analysis slice. Rows for valid indices with no
 * resource offset must be explicit BACKING_NO_OFFSET entries. */
typedef struct FullResourceCatalog {
    FullResourceEntry *entries;
    size_t entry_count;
    uint32_t resource_count[5];
    uint8_t bounds_known[5];
    uint8_t entries_complete[5];
    uint64_t reset_epoch;
    uint8_t manifest_sha256[FULL_RESOURCE_SHA256_SIZE];
} FullResourceCatalog;

typedef struct FullResourceRequest {
    uint8_t version;
    uint8_t dialect;
    uint8_t op;
    uint8_t game_is_maniac;
    int32_t resolved_id;
    uint8_t subcommand;
    uint8_t active_script_is_9;
    uint8_t identity_is_bound;
    FullResourceIdentity expected_identity;
    uint32_t explicit_kind; /* LOAD/LOCK/UNLOCK only; ROUTINE derives kind. */
} FullResourceRequest;

typedef struct FullResourceDelta {
    uint8_t field;
    uint8_t before;
    uint8_t after;
} FullResourceDelta;

typedef struct FullResourceResult {
    uint8_t status;
    uint32_t kind;
    int32_t id;
    uint32_t delta_count;
    FullResourceDelta deltas[2];
    FullResourceIdentity identity;
} FullResourceResult;

/* Mutates only the matched entry's logical resident/locked fields. Catalog
 * identity and bytes remain immutable; caller owns the catalog and view data. */
enum FullResourceStatus full_resource_apply(FullResourceCatalog *catalog,
    const FullResourceRequest *request,
    FullResourceResult *result);

/* Explicit cache eviction model for source nukeResource() behavior. */
enum FullResourceStatus full_resource_nuke(FullResourceEntry *entry,
    const FullResourceIdentity *expected, FullResourceResult *result);

#endif
