/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_OBJECT_CONTEXT_CATALOG_H
#define FDISBULL_OBJECT_CONTEXT_CATALOG_H
#include "qapi/error.h"
#include "qobject/qdict.h"
#include "object_context.h"
/* Parse optional object_context without copying owner/state authority. Version,
 * dialect, epoch and catalog hash come only from the admitted resource runtime;
 * table_count is the caller's existing authoritative global table capacity. */
bool object_context_catalog_admit(const QDict *context,const FullResourceRuntime *resources,size_t table_count,
 FullResourceVerifyBytes verify,void *verify_opaque,ObjectContextRuntime **out,Error **errp);
#endif
