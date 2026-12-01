/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_ACTOR_V0_COSTUME_H
#define FDISBULL_ACTOR_V0_COSTUME_H
#include "actor_costume.h"
typedef struct ActorV0CostumeState {
 ActorCostumeData channels;uint8_t command,new_command;int8_t anim_repeat,repeat_new[8];bool flipped[8];
} ActorV0CostumeState;
typedef struct ActorV0CostumeRequest {
 ActorLogicSource source;uint64_t reset_epoch,actor_generation,resource_generation;
 uint16_t actor_id,costume_id;char resource_sha256[65];
} ActorV0CostumeRequest;
typedef enum ActorV0CostumeStatus { V0C_CHANGED,V0C_NOOP,V0C_INVALID,V0C_NEED_RESOURCE,
 V0C_HASH_MISMATCH,V0C_MALFORMED,V0C_CAPACITY } ActorV0CostumeStatus;
typedef struct ActorV0CostumeResult {
 ActorV0CostumeStatus status;ActorV0CostumeRequest request;ActorV0CostumeState before,after;
 bool resource_used;uint8_t updated_limb_mask;
} ActorV0CostumeResult;
typedef bool (*ActorV0VerifyResource)(const uint8_t *,size_t,const char *);
/* Pure v0 command decode; caller validates active instruction, actor/source
 * generation and immutable resource identity, then stages all effects. No
 * playback/tick behavior is implied. Frame/usemask are unused by source. */
ActorV0CostumeResult actor_v0_costume_decode(const ActorV0CostumeRequest *request,
 const ActorV0CostumeState *before,const uint8_t *resource,size_t size,ActorV0VerifyResource verify);
#endif
