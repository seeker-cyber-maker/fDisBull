/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_ACTOR_COSTUME_DECODE_H
#define FDISBULL_SCUMM_ACTOR_COSTUME_DECODE_H
#include "actor_costume.h"
typedef bool (*ActorCostumeHashVerifier)(const uint8_t *,size_t,const char *);
typedef struct ActorCostumeDecodeRequest {
    ActorLogicSource source; uint64_t reset_epoch,actor_generation,resource_generation;
    uint16_t actor_id,costume_id,facing,usemask; unsigned version; uint32_t frame;
    bool old_bundle_no_new_costumes;
    char resource_sha256[65];
} ActorCostumeDecodeRequest;
typedef enum ActorCostumeDecodeStatus { ACD_OK, ACD_NO_ANIMATION, ACD_INVALID,
    ACD_MISSING_RESOURCE, ACD_HASH_MISMATCH, ACD_MALFORMED, ACD_CAPACITY } ActorCostumeDecodeStatus;
typedef struct ActorCostumeDecodeResult {
    ActorCostumeDecodeStatus status; ActorCostumeDecodeRequest request;
    ActorCostumeData before,after; uint32_t animation; uint16_t channel_mask;
} ActorCostumeDecodeResult;
/* Pure staged classic old-bundle v1/v2 decode with explicit channel usemask. Caller
 * admits immutable exact resource and hash verifier; no supplied adjustment is
 * accepted as an acknowledgement. On OK/NO_ANIMATION caller must compare the
 * entire request and before-state against its live source, epoch, generation,
 * actor and resource before atomically committing after-state. No frame/tick,
 * palette, renderer or sound service completion is implied. */
ActorCostumeDecodeResult actor_costume_decode(const ActorCostumeDecodeRequest *request,
    const ActorCostumeData *before,const uint8_t *resource,size_t size,
    ActorCostumeHashVerifier verify);
/* Revalidates exact current source, actor/resource generation, digest and
 * channel before-state; stale/tampered results leave state unchanged. */
bool actor_costume_decode_commit(const ActorCostumeDecodeResult *result,
    const ActorCostumeDecodeRequest *current,ActorLogicState *state,
    ActorCostumeData *data,size_t count,const uint8_t *resource,size_t size,
    ActorCostumeHashVerifier verify);
#endif
