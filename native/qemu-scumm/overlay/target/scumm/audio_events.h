/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_AUDIO_EVENTS_H
#define FDISBULL_SCUMM_AUDIO_EVENTS_H
#include "audio_logic.h"
#include "transaction.h"
/* Observer-only serialization of an already committed audio operation.
 * False reports invalid input or journal staging loss, never execution failure. */
bool audio_events_stage(ScummTxnBatch *, const AudioLogicState *,
                        const AudioLogicState *, const AudioLogicResult *,
                        const char catalog_sha256[65]);
#endif
