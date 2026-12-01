/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDB_SCUMM_OBJECT_CONTEXT_H
#define FDB_SCUMM_OBJECT_CONTEXT_H
#include "object_inventory_logic.h"
#include "full_resource_runtime.h"

#define OBJECT_CONTEXT_MAX_ROWS 4096u
#define OBJECT_CONTEXT_MAX_OBCD_BYTES 65535u
#define OBJECT_CONTEXT_MAX_TOTAL_BYTES (16u * 1024u * 1024u)
#define OBJECT_CONTEXT_SHA256_HEX 65u

typedef enum ObjectContextStatus {
    OBJECT_CONTEXT_OK=0, OBJECT_CONTEXT_INVALID, OBJECT_CONTEXT_PROVENANCE,
    OBJECT_CONTEXT_NEEDS_CONTEXT, OBJECT_CONTEXT_STALE, OBJECT_CONTEXT_CAPACITY,
    OBJECT_CONTEXT_HOOKS_PENDING
} ObjectContextStatus;
typedef enum ObjectContextCopyKind { OBJECT_CONTEXT_LOCAL=0, OBJECT_CONTEXT_INVENTORY=1 } ObjectContextCopyKind;
typedef enum ObjectContextChangeField {
    OBJECT_CONTEXT_OWNER=1, OBJECT_CONTEXT_STATE, OBJECT_CONTEXT_LOCAL_PRESENT,
    OBJECT_CONTEXT_INVENTORY_ID, OBJECT_CONTEXT_OBCD_PREPOSITION,
    OBJECT_CONTEXT_OBCD_COPY_SHA256
} ObjectContextChangeField;
/* Candidate field for ScummObjectChangeField extension; not emitted through
 * shared SCENE code until the owner adds the public enum/serializer mapping. */
enum { OBJECT_CONTEXT_SCENE_PREPOSITION = 18 };
typedef enum ObjectContextHook {
    OBJECT_CONTEXT_HOOK_STOP_OBJECT_SCRIPT=1u<<0,
    OBJECT_CONTEXT_HOOK_DIRTY_OBJECT_RECT=1u<<1,
    OBJECT_CONTEXT_HOOK_CLEAR_DRAW_QUEUE=1u<<2,
    OBJECT_CONTEXT_HOOK_REDRAW_INVENTORY=1u<<3,
    OBJECT_CONTEXT_HOOK_NUKE_FLOATING=1u<<4
} ObjectContextHook;

typedef struct ObjectContextSourceSpan {
    uint32_t resource_kind;
    int32_t resource_id;
    uint64_t view_id, generation;
    uint16_t source_local_slot;
    uint16_t reserved;
    uint8_t version, dialect, old_bundle;
    uint32_t offset, size;
    char resource_sha256[OBJECT_CONTEXT_SHA256_HEX];
    char span_sha256[OBJECT_CONTEXT_SHA256_HEX];
} ObjectContextSourceSpan;
typedef struct ObjectContextRowSpec {
    int32_t object_id;
    uint8_t object_kind; /* OIKind; v1/v2 require foreground */
    uint8_t copy_kind;   /* local or inventory */
    uint16_t slot;       /* local object index or inventory index; zero is valid metadata */
    uint8_t present, floating, bytes_available;
    ObjectContextSourceSpan source;
} ObjectContextRowSpec;
typedef struct ObjectContextSpec {
    uint8_t version, dialect, old_bundle;
    uint64_t initial_epoch;
    int32_t global_object_count;
    uint32_t row_count, inventory_capacity, inventory_count;
    const ObjectContextRowSpec *rows; /* canonical order: copy_kind then slot */
    const int32_t *inventory_ids; /* capacity-sized, zero means empty */
    uint8_t local_complete, inventory_complete;
    char catalog_sha256[OBJECT_CONTEXT_SHA256_HEX];
    char expected_catalog_sha256[OBJECT_CONTEXT_SHA256_HEX];
} ObjectContextSpec;
typedef struct ObjectContextEntry {
    OIObject object, initial_object;
    uint8_t copy_kind, bytes_available, bytes_owner;
    uint32_t source_kind, source_size, source_offset;
    uint16_t source_local_slot;
    uint8_t source_version, source_dialect, source_old_bundle;
    int32_t source_id;
    uint64_t source_view_id, source_generation;
    char source_sha256[OBJECT_CONTEXT_SHA256_HEX];
    char span_sha256[OBJECT_CONTEXT_SHA256_HEX];
    uint8_t initial_row;
    uint8_t *initial_bytes, *bytes;
} ObjectContextEntry;
typedef struct ObjectContextRuntime {
    uint8_t version, dialect, old_bundle, local_complete, inventory_complete;
    uint64_t epoch;
    uint64_t mutation_generation;
    int32_t global_object_count;
    uint32_t row_count, initial_row_count, row_capacity, inventory_capacity, inventory_count, initial_inventory_count;
    ObjectContextEntry *rows;
    int32_t *initial_inventory_ids, *inventory_ids;
    OIObject *oi_objects;
    OITableEntry *table_rows;
    size_t table_capacity;
    char catalog_sha256[OBJECT_CONTEXT_SHA256_HEX];
} ObjectContextRuntime;
typedef struct ObjectContextBindings {
    const uint8_t *owner, *state;
    size_t table_count;
    uint8_t owner_known, state_known, object_table_known;
    uint8_t local_table_known, ego_owner_known;
    uint8_t ego_owner;
    uint8_t command_object_known;
    int32_t command_object;
} ObjectContextBindings;
typedef struct ObjectContextCallsite {
    uint8_t version, dialect, old_bundle;
    uint8_t operation;
    int32_t resolved_id, resolved_secondary;
    uint32_t view_id, pc, next_pc;
    uint64_t slot_generation, object_epoch;
    uint16_t slot;
    char code_sha256[OBJECT_CONTEXT_SHA256_HEX];
    char catalog_sha256[OBJECT_CONTEXT_SHA256_HEX];
} ObjectContextCallsite;
typedef bool (*ObjectContextValidateCallsite)(const ObjectContextCallsite *callsite, void *opaque);
/* Verifies that the declared OBCD span belongs to this object and source room
 * local slot; hashing alone is not sufficient object identity evidence. */
typedef bool (*ObjectContextVerifyOBCDSpan)(const ObjectContextRowSpec *row,
    const FullResourceEntry *resource, void *opaque);
typedef struct ObjectContextChange {
    uint16_t domain, field;
    int32_t subject;
    uint8_t copy_kind;
    uint16_t slot;
    uint32_t source_kind;
    uint16_t source_local_slot;
    uint8_t source_version, source_dialect, source_old_bundle;
    int32_t source_id;
    uint64_t source_view_id, source_generation;
    uint32_t source_offset, source_size;
    char source_sha256[OBJECT_CONTEXT_SHA256_HEX];
    uint64_t before, after;
} ObjectContextChange;
typedef struct ObjectContextStage {
    ObjectContextStatus status;
    OIResult result;
    ObjectContextCallsite callsite;
    uint64_t epoch, mutation_generation;
    uint32_t required_hooks, change_count, change_capacity;
    uint8_t no_pending_hooks;
    ObjectContextChange *changes;
    uint8_t *inventory_copy;
    uint32_t inventory_copy_size;
    uint16_t inventory_copy_slot;
    int32_t inventory_copy_object;
} ObjectContextStage;

/* Admission binds every available OBCD copy to an exact immutable admitted room
 * resource and independently verifies the span. No source bytes enter snapshots. */
ObjectContextStatus object_context_admit(const ObjectContextSpec *spec,
    const FullResourceRuntime *resources, FullResourceVerifyBytes verify_bytes,
    void *verify_opaque, ObjectContextVerifyOBCDSpan verify_object_span,
    void *object_span_opaque, ObjectContextRuntime **out);
void object_context_free(ObjectContextRuntime *runtime);
/* Builds a logical view from authoritative native owner/state arrays. */
ObjectContextStatus object_context_bind(ObjectContextRuntime *runtime,
    const ObjectContextBindings *bindings, OIContext *out);
ObjectContextStatus object_context_stage(ObjectContextRuntime *runtime,
    const ObjectContextCallsite *callsite, const ObjectContextBindings *bindings,
    ObjectContextValidateCallsite validate, void *validate_opaque,
    ObjectContextStage *out);
void object_context_stage_clear(ObjectContextStage *stage);
/* Applies the source-backed OBCD preposition update for a hook-free setter. */
ObjectContextStatus object_context_apply_preposition(ObjectContextRuntime *runtime,
    const ObjectContextStage *stage, ObjectContextValidateCallsite validate,
    void *validate_opaque);
ObjectContextStatus object_context_reset(ObjectContextRuntime *runtime,
    uint64_t expected_epoch, uint64_t new_epoch,
    uint8_t *owner, uint8_t *state, const uint8_t *initial_owner,
    const uint8_t *initial_state, size_t table_count);
/* Digest is a deterministic checkpoint over identity and state hashes; it never
 * returns or serializes the OBCD bytes themselves. */
bool object_context_snapshot_digest(const ObjectContextRuntime *runtime,
    const uint8_t *owner, const uint8_t *state, size_t table_count,
    FullResourceDigestBytes digest_bytes, void *digest_opaque,
    char out_sha256[OBJECT_CONTEXT_SHA256_HEX]);
#endif
