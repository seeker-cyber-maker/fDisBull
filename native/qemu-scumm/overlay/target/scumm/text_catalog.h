/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_TEXT_CATALOG_H
#define FDISBULL_SCUMM_TEXT_CATALOG_H
#include "qapi/error.h"
#include "qobject/qdict.h"
#include "text_context.h"
bool text_catalog_admit(const QDict *,unsigned version,unsigned dialect,uint64_t epoch,const char hash[65],TextPrintContext **out,Error **errp);
void text_catalog_free(TextPrintContext *);
#endif
