/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef FDISBULL_SCUMM_ACTOR_NAME_H
#define FDISBULL_SCUMM_ACTOR_NAME_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
typedef struct ActorNameSource {
    uint32_t view_id, resource_kind, resource_id, body_offset, body_size;
    char resource_sha256[65],code_sha256[65];
} ActorNameSource;
typedef struct ActorNameEntry {
    bool present; ActorNameSource source; uint32_t instruction_pc,start,size;
} ActorNameEntry;
typedef enum ActorNameStatus { AN_CHANGED, AN_UNCHANGED, AN_INVALID, AN_BAD_ACTOR,
    AN_TRUNCATED, AN_UNSUPPORTED } ActorNameStatus;
/* Bytes are a CPU-verified immutable source body. The wrapper verifies the
 * resource/body hashes and view/generation against its registry. Only classic
 * no-translation framing is modeled. The saved span includes its zero. */
ActorNameStatus actor_name_set(ActorNameEntry *entries,size_t count,int32_t actor_id,
    unsigned version,unsigned dialect,bool translation_enabled,const ActorNameSource *source,
    const uint8_t *bytes,size_t size,uint32_t instruction_pc,uint32_t start);
/* Snapshot v1: LE32 count, then one 161-byte record per actor. A record is a
 * presence byte, eight LE32 identity/span fields, and two 64-byte lowercase
 * hex digests (resource then body). Empty records are all zero. */
size_t actor_name_snapshot_size(size_t count);
bool actor_name_snapshot_encode(const ActorNameEntry *entries,size_t count,uint8_t *out,size_t size);
#endif
