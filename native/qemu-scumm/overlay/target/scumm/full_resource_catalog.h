/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_FULL_RESOURCE_CATALOG_H
#define FDISBULL_FULL_RESOURCE_CATALOG_H
#include "qapi/error.h"
#include "qobject/qdict.h"
#include "full_runtime.h"

/* Loader must enforce safe relative traversal, regular file and exact size;
 * on success returns g_free-owned bytes. Verify must perform real SHA-256. */
typedef bool (*FullCatalogLoad)(const char *path,uint32_t size,uint8_t **bytes,void *opaque,Error **errp);
typedef bool (*FullCatalogVerify)(const uint8_t *bytes,uint32_t size,const char *sha,void *opaque);
typedef struct FullResourceAdmission {
    FullResourceRuntime runtime;FullResourceEntry *entries,*initial;
    FullResourceSourceRow *rows;uint8_t **owned_bytes;char (*hashes)[65];
    uint32_t *body_offset,*body_size;char (*body_hashes)[65];
    int32_t root_alias,*global_aliases;size_t row_count,global_count;
    bool game_is_maniac;
} FullResourceAdmission;
/* catalog is the full outer catalog, containing resource_context. Root and
 * globals are immutable executable bodies, already independently verified.
 * Success transfers a heap-owned admission to *out; failure leaves *out and
 * all caller inputs untouched. Alias indices address runtime.catalog.entries. */
bool full_resource_catalog_admit(const QDict *catalog,unsigned version,unsigned dialect,
    const char *catalog_sha,uint64_t reset_epoch,bool scheduler,uint16_t root_script_id,
    const uint8_t *root_code,uint32_t root_size,const ScummFullResource *globals,size_t global_count,
    FullCatalogLoad load,FullCatalogVerify verify,void *opaque,FullResourceAdmission **out,Error **errp);
void full_resource_catalog_free(FullResourceAdmission *admission);
#endif
