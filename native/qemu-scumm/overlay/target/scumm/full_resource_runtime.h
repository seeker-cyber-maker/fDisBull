/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FULL_RESOURCE_RUNTIME_H
#define FULL_RESOURCE_RUNTIME_H
#include "full_resource_logic.h"

#define FULL_RESOURCE_RUNTIME_MAX_ROWS 1024u
#define FULL_RESOURCE_SHA256_HEX 65u

/* Explicit mapping from early.c's enum ScummResourceType values. These are
 * intentionally different from the pinned ScummVM ResType values. */
enum FullResourceScummType {
    FULL_RESOURCE_SCUMM_COSTUME=0,
    FULL_RESOURCE_SCUMM_ROOM=1,
    FULL_RESOURCE_SCUMM_SCRIPT=2,
    FULL_RESOURCE_SCUMM_SOUND=3
};
enum FullResourceSceneDomain { FULL_RESOURCE_SCENE_RESOURCE=3 };
enum FullResourceSceneField {
    FULL_RESOURCE_SCENE_AVAILABLE=1,
    FULL_RESOURCE_SCENE_RESIDENT=2,
    FULL_RESOURCE_SCENE_LOCKED=3
};

/* Handler IDs are from the source-pinned lexicographic handler registry.
 * validate_registry.py checks these names and values against its JSON input. */
enum FullResourceHandlerId {
    FULL_RESOURCE_H_O2_ROUTINES=44,
    FULL_RESOURCE_H_LOAD_COSTUME=120,
    FULL_RESOURCE_H_LOAD_ROOM=121,
    FULL_RESOURCE_H_LOAD_SCRIPT=123,
    FULL_RESOURCE_H_LOAD_SOUND=124,
    FULL_RESOURCE_H_LOCK_COSTUME=125,
    FULL_RESOURCE_H_LOCK_ROOM=126,
    FULL_RESOURCE_H_LOCK_SCRIPT=127,
    FULL_RESOURCE_H_LOCK_SOUND=128,
    FULL_RESOURCE_H_UNLOCK_COSTUME=141,
    FULL_RESOURCE_H_UNLOCK_ROOM=142,
    FULL_RESOURCE_H_UNLOCK_SCRIPT=143,
    FULL_RESOURCE_H_UNLOCK_SOUND=144
};

typedef struct FullResourceSourceRow {
    uint32_t scumm_type;
    uint32_t id;
    uint32_t size;
    uint8_t version, dialect;
    const uint8_t *bytes;
    uint32_t view_id;
    uint64_t view_generation;
    const char *sha256;
    uint8_t backing;
    uint8_t initial_resident;
    uint8_t initial_locked;
} FullResourceSourceRow;

typedef struct FullResourceManifest {
    uint8_t version;
    uint8_t dialect;
    const char *manifest_sha256;
    const char *expected_manifest_sha256;
    const char *catalog_sha256;
    uint64_t reset_epoch;
    uint32_t resource_count[5];
    uint8_t bounds_known[5];
    uint8_t entries_complete[5];
} FullResourceManifest;

typedef bool (*FullResourceVerifyBytes)(const uint8_t *bytes, uint32_t size,
                                        const char *expected_sha256,
                                        void *opaque);
typedef bool (*FullResourceVerifyCatalogRow)(const FullResourceManifest *manifest,
    const FullResourceSourceRow *row, void *opaque);
struct FullResourceCallsite;
typedef bool (*FullResourceDigestBytes)(const uint8_t *bytes, size_t size,
                                        char out_sha256[FULL_RESOURCE_SHA256_HEX],
                                        void *opaque);
typedef uint16_t (*FullResourceHandlerLookup)(unsigned version,
                                               unsigned opcode,
                                               void *opaque);
/* Integration callback validates the decoded instruction frame and proves
 * resolved_id/subop came from that instruction and live variable context. */
typedef bool (*FullResourceValidateInstruction)(const struct FullResourceCallsite *callsite,
                                                void *opaque);

typedef struct FullResourceRuntime {
    FullResourceCatalog catalog;
    FullResourceEntry *initial_entries;
    size_t initial_capacity;
    uint8_t version, dialect;
    uint64_t reset_epoch;
    uint32_t initial_resource_count[5];
    uint8_t initial_bounds_known[5], initial_entries_complete[5];
    char manifest_sha256[FULL_RESOURCE_SHA256_HEX];
    char catalog_sha256[FULL_RESOURCE_SHA256_HEX];
    bool initialized;
} FullResourceRuntime;

typedef struct FullResourceCallsite {
    uint8_t version, dialect;
    uint16_t handler_id, slot;
    uint8_t opcode, subop;
    int32_t resolved_id;
    uint8_t game_is_maniac, active_script_known, active_script_present;
    uint16_t active_script_number;
    uint8_t slot_generation_known;
    uint64_t reset_epoch, slot_generation, retired;
    uint32_t active_view_id, pc, next_pc, code_size;
    const uint8_t *code_bytes;
    const char *code_sha256;
    const char *catalog_sha256;
} FullResourceCallsite;

typedef struct FullResourceSceneChange {
    uint16_t domain, field;
    uint32_t subject, source_id, resource_id, resource_scumm_type;
    uint64_t source_generation;
    char source_sha256[FULL_RESOURCE_SHA256_HEX];
    uint64_t before, after;
} FullResourceSceneChange;

typedef struct FullResourceEvent {
    uint8_t version, dialect, status, operation;
    uint8_t game_is_maniac, active_script_context_known, active_script_present;
    uint16_t handler_id, slot;
    uint16_t active_script_number;
    uint8_t opcode, subop;
    int32_t resolved_id, resource_id;
    uint32_t resource_kind, resource_scumm_type;
    uint64_t reset_epoch, slot_generation, retired;
    uint8_t slot_generation_known;
    uint32_t active_view_id, pc, next_pc;
    char code_sha256[FULL_RESOURCE_SHA256_HEX];
    char manifest_sha256[FULL_RESOURCE_SHA256_HEX];
    char catalog_sha256[FULL_RESOURCE_SHA256_HEX];
    FullResourceIdentity resource_identity;
    uint32_t resource_size;
    uint8_t resource_backing;
    uint32_t delta_count;
    FullResourceDelta deltas[2];
    uint32_t scene_change_count;
    FullResourceSceneChange scene_changes[2];
} FullResourceEvent;

typedef struct FullResourceResetDelta {
    uint32_t kind;
    int32_t id;
    uint8_t field, before, after;
    FullResourceIdentity identity;
} FullResourceResetDelta;

bool full_resource_kind_from_scumm(uint32_t scumm_type, uint32_t *kind);
bool full_resource_scumm_from_kind(uint32_t kind, uint32_t *scumm_type);

/* Caller supplies bounded entry storage. Init validates all source rows and
 * receipt hashes before writing either output buffer or runtime state. */
enum FullResourceStatus full_resource_runtime_init(
    FullResourceRuntime *runtime, const FullResourceManifest *manifest,
    const FullResourceSourceRow *rows, size_t row_count,
    FullResourceEntry *entry_storage, size_t entry_capacity,
    FullResourceEntry *initial_storage, size_t initial_capacity,
    FullResourceVerifyBytes verify_bytes,
    FullResourceVerifyCatalogRow verify_catalog_row, void *verify_opaque);

/* Reset is atomic on stale epoch/short delta buffer. Source rows, backing
 * bytes, view IDs, hashes and generations remain immutable. */
enum FullResourceStatus full_resource_runtime_reset(
    FullResourceRuntime *runtime, uint64_t new_epoch,
    FullResourceResetDelta *deltas, size_t delta_capacity,
    size_t *delta_count);
size_t full_resource_reset_scene_changes(const FullResourceResetDelta *deltas,
    size_t delta_count, FullResourceSceneChange *out, size_t out_capacity);

enum FullResourceStatus full_resource_runtime_dispatch(
    FullResourceRuntime *runtime, const FullResourceCallsite *callsite,
    FullResourceHandlerLookup handler_lookup, void *lookup_opaque,
    FullResourceValidateInstruction validate_instruction, void *instruction_opaque,
    FullResourceVerifyBytes verify_bytes, void *verify_opaque,
    FullResourceEvent *event);

/* Stable compact JSON, sorted by logic kind then ID, with no byte contents. */
bool full_resource_snapshot_json(const FullResourceRuntime *runtime,
    FullResourceVerifyBytes verify_bytes, void *verify_opaque,
    char *buffer, size_t capacity, size_t *written);
bool full_resource_event_json(const FullResourceEvent *event,
    char *buffer, size_t capacity, size_t *written);
bool full_resource_reset_json(const FullResourceRuntime *runtime,
    uint64_t previous_epoch, const FullResourceResetDelta *deltas,
    size_t delta_count, char *buffer, size_t capacity, size_t *written);
bool full_resource_snapshot_digest(const FullResourceRuntime *runtime,
    FullResourceVerifyBytes verify_bytes, void *verify_opaque,
    FullResourceDigestBytes digest_fn, void *opaque,
    char *json_buffer, size_t json_capacity,
    char digest_out[FULL_RESOURCE_SHA256_HEX]);

#endif
