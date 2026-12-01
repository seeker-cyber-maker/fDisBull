/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_VERB_EVENTS_H
#define FDISBULL_VERB_EVENTS_H
#include "verb_complement.h"
#include "transaction.h"
typedef bool (*VerbEventsVerifyPost)(const VerbComplementPlan *,void *);
/* Invoke only after the real atomic commit; verify binds actual postcommit CPU.
 * Ordered history is observer-only and bounded batch loss is not guest failure. */
bool verb_events(ScummTxnBatch *,const VerbComplement *,const VerbComplement *,const VerbComplementPlan *,VerbEventsVerifyPost,void *);
#endif
