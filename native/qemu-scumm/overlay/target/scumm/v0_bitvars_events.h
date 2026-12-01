/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_V0_BITVARS_EVENTS_H
#define FDISBULL_V0_BITVARS_EVENTS_H
#include "v0_bitvars.h"
#include "transaction.h"
/* Observer-only: verify binds the actual postcommit CPU and source. */
bool v0_bits_events(ScummTxnBatch *,const V0BitsContext *,const V0BitsPlan *,V0BitsVerify,void *);
#endif
