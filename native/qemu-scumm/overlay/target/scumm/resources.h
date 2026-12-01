/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDB_SCUMM_RESOURCES_H
#define FDB_SCUMM_RESOURCES_H

#include "qemu/typedefs.h"
#include "early.h"
#include "full_runtime.h"

#define SCUMM_OBJECT_MAX 4096u

/* Immutable decoded bytes; runtime residency and locks live in ScummRuntime.
 * These digests bind data identity. They do not authenticate a publisher. */
typedef struct ScummResourceBank {
    char manifest_sha256[65];
    char source_receipt_sha256[65];
    char index_sha256[65], archive_sha256[65];
    uint16_t object_count;
    uint8_t initial_owner[SCUMM_OBJECT_MAX], initial_state[SCUMM_OBJECT_MAX];
    uint8_t *bytes[SCUMM_RESOURCE_TYPES][SCUMM_RESOURCE_SLOTS];
    char sha256[SCUMM_RESOURCE_TYPES][SCUMM_RESOURCE_SLOTS][65];
} ScummResourceBank;

/* Startup-only, synchronous: failure leaves both outputs unchanged. */
bool scumm_resource_bank_load(const char *manifest_path,
                             const uint8_t *code, size_t code_size,
                             ScummRuntime *runtime, ScummResourceBank **bank, bool require_object_index,
                             Error **errp);
bool scumm_object_receipt_load(const char *path, ScummResourceBank *bank, Error **errp);
bool scumm_full_catalog_load(const char *path,const uint8_t *code,size_t code_size,
                             unsigned version,unsigned *dialect,ScummFullState *full,
                             char catalog_sha256[65],Error **errp);
void scumm_resource_bank_free(ScummResourceBank *bank);

#endif
