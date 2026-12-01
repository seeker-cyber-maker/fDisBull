/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_NARRATOR_EVENTS_H
#define FDISBULL_NARRATOR_EVENTS_H
#include "text_narrator_coordinator.h"
#include "transaction.h"
/* Append-only domain IDs after existing UI=11; Studio owns shared enum wiring.
 * text9=slot color; dialog1..16 (15=direct variable,16=charsetColor);
 * text_ui1..16 (14/15 subject=dirty strip; others subject0);
 * audio_talk1 mode,2 handle,3 generation (subject0). */
enum { NARRATOR_DOMAIN_DIALOG=12,NARRATOR_DOMAIN_TEXT_UI=13,NARRATOR_DOMAIN_AUDIO_TALK=14 };
typedef bool (*NarratorEventsHash)(const uint8_t *,size_t,char out[65],void *);
/* Prevalidates entire captured trace before staging any rows; ordinary bounded
 * observer drops are accounted by ScummTxnBatch and never change execution.
 * False is invalid/incomplete history or counter exhaustion, not guest fault. */
bool narrator_events_stage(ScummTxnBatch *,const NarratorPlan *,const char catalog_sha256[65],NarratorEventsHash,void *);
#endif
