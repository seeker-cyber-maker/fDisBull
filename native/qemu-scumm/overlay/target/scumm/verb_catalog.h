/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDB_VERB_CATALOG_H
#define FDB_VERB_CATALOG_H
#include "qapi/error.h"
#include "qobject/qdict.h"
#include "verb_authority.h"
#include "verb_complement.h"
#include "verb_declaration.h"
bool verb_catalog_parse(const QDict *,uint8_t,VerbDeclaration **,Error **);
void verb_catalog_free(VerbDeclaration *);
#endif
