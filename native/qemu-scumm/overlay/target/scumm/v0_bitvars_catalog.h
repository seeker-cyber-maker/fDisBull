/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_V0_BITVARS_CATALOG_H
#define FDISBULL_V0_BITVARS_CATALOG_H
#include "qapi/error.h"
#include "qobject/qdict.h"
#include "v0_bitvars.h"
/* Immutable authored declaration; caller binds catalog hash and epoch at init. */
typedef struct V0BitsDeclaration {uint8_t initial[V0_BITS_BYTES];} V0BitsDeclaration;
bool v0_bits_catalog_parse(const QDict *,uint8_t version,uint8_t dialect,V0BitsDeclaration **out,Error **);
void v0_bits_catalog_free(V0BitsDeclaration *);
#endif
