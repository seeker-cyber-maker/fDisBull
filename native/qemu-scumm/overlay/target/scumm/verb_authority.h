/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDB_VERB_AUTHORITY_H
#define FDB_VERB_AUTHORITY_H
#include "verb_logic.h"
#include "source_view.h"
/* Immutable authored reset seeds; live runtime/provenance remain sole stores. */
typedef struct VerbAuthority {
 ScummRuntime *runtime;ScummVerbProvenance *provenance;const ScummViewRegistry *views;
 ScummVerb initial[SCUMM_VERBS];ScummVerbProvenance initial_provenance;
 uint8_t version;uint64_t epoch,generation;char catalog_sha256[65];
} VerbAuthority;
typedef bool (*VerbAuthorityDigest)(const uint8_t *,size_t,const char [65],void *);
#define VERB_AUTHORITY_SNAPSHOT_SIZE (94u+SCUMM_VERBS*102u)
/* Verify callback must be a real SHA-256 comparison in the native caller.
 * This source-only helper does not enable runtime.enabled or legacy resources. */
bool verb_authority_init(VerbAuthority *,ScummRuntime *,ScummVerbProvenance *,const ScummViewRegistry *,uint8_t,const char [65],const ScummVerb [SCUMM_VERBS],const ScummVerbProvenance *,uint64_t,VerbAuthorityDigest,void *);
/* Outer coordinator preflights all owners, then checks ready before its first
 * common mutation. Apply is infallible under exclusive ownership; immutable
 * view bytes and this authority must not change between ready and apply. */
typedef struct VerbAuthorityResetPlan {
 VerbAuthority *owner;ScummRuntime *runtime;ScummVerbProvenance *provenance;const ScummViewRegistry *views;
 uint64_t old_epoch,old_generation,new_epoch;uint8_t version;char catalog_sha256[65];
 ScummVerb seed[SCUMM_VERBS];ScummVerbProvenance seed_provenance;
} VerbAuthorityResetPlan;
bool verb_authority_reset_prepare(VerbAuthority *,uint64_t,VerbAuthorityDigest,void *,VerbAuthorityResetPlan *);
bool verb_authority_reset_ready(const VerbAuthorityResetPlan *);
void verb_authority_reset_apply(const VerbAuthorityResetPlan *);
/* Convenience for standalone tests; not an atomic multi-owner reset. */
bool verb_authority_reset(VerbAuthority *,uint64_t,VerbAuthorityDigest,void *);
bool verb_authority_snapshot(const VerbAuthority *,uint8_t *,size_t);
#endif
